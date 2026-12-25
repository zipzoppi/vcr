#define _GNU_SOURCE
#include <dlfcn.h>
#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define SAMPLE_RATE 48000
#define BLOCK_SIZE 512
#define MAX_SLOTS 16
#define MON_RING_FRAMES 16384

/* PulseAudio ABI definitions (matching pulse/simple.h & pulse/sample.h) */
#define PA_SAMPLE_FLOAT32LE 5
#define PA_STREAM_PLAYBACK 1
#define PA_STREAM_RECORD 2

typedef struct {
    int format;
    uint32_t rate;
    uint8_t channels;
} pa_sample_spec;

typedef struct {
    uint32_t maxlength;
    uint32_t tlength;
    uint32_t prebuf;
    uint32_t minreq;
    uint32_t fragsize;
} pa_buffer_attr;

typedef void* (*fn_pa_simple_new)(
    const char *server,
    const char *name,
    int dir,
    const char *dev,
    const char *stream_name,
    const pa_sample_spec *ss,
    const void *map,
    const pa_buffer_attr *attr,
    int *error
);
typedef void (*fn_pa_simple_free)(void *s);
typedef int (*fn_pa_simple_read)(void *s, void *data, size_t bytes, int *error);
typedef int (*fn_pa_simple_write)(void *s, const void *data, size_t bytes, int *error);

static void *pa_lib = NULL;
static fn_pa_simple_new p_pa_simple_new = NULL;
static fn_pa_simple_free p_pa_simple_free = NULL;
static fn_pa_simple_read p_pa_simple_read = NULL;
static fn_pa_simple_write p_pa_simple_write = NULL;

static int load_pulse_lib(void) {
    if (pa_lib) return 0;
    pa_lib = dlopen("libpulse-simple.so.0", RTLD_LAZY);
    if (!pa_lib) return -1;
    p_pa_simple_new = (fn_pa_simple_new)dlsym(pa_lib, "pa_simple_new");
    p_pa_simple_free = (fn_pa_simple_free)dlsym(pa_lib, "pa_simple_free");
    p_pa_simple_read = (fn_pa_simple_read)dlsym(pa_lib, "pa_simple_read");
    p_pa_simple_write = (fn_pa_simple_write)dlsym(pa_lib, "pa_simple_write");
    if (!p_pa_simple_new || !p_pa_simple_free || !p_pa_simple_read || !p_pa_simple_write) {
        return -2;
    }
    return 0;
}

/* DSP Parameters */
typedef struct {
    int enabled;           /* 1 = effects active, 0 = bypass */
    int mic_muted;         /* 1 = mute mic to virtual mic */
    int monitor_voice;     /* 1 = hear own processed voice in speakers */
    int monitor_soundboard;/* 1 = hear soundboard in speakers */

    float mic_gain;          /* 0.0 .. 3.0 */
    float noise_gate;        /* 0.0 .. 0.1 */
    float pitch_semitones;   /* -12.0 .. +12.0 */
    float formant_semitones; /* -12.0 .. +12.0 */
    float bass_gain;         /* -1.0 .. +1.0 */
    float treble_gain;       /* -1.0 .. +1.0 */
    float radio_mix;         /* 0.0 .. 1.0 */
    float robot_mix;         /* 0.0 .. 1.0 */
    float robot_freq;        /* 20.0 .. 180.0 Hz */
    float chorus_mix;        /* 0.0 .. 1.0 */
    float drive;             /* 0.0 .. 1.0 */
    float reverb_mix;        /* 0.0 .. 1.0 */
    float nasal_mix;         /* 0.0 .. 1.0 (cartoon/nasal formant EQ) */
    float slomo_speed;       /* 0.40 .. 1.00 (1.0 = normal, <0.98 = slow motion) */

    float sb_master_vol;     /* 0.0 .. 2.0 */
    float monitor_vol;       /* 0.0 .. 2.0 */
} dsp_params_t;

/* Soundboard playback slot */
typedef struct {
    int active;
    int id;
    int preview_only;   /* 1 = only local monitor, 0 = virtual mic + monitor */
    float *pcm;         /* interleaved stereo float32 @ 48kHz (owned copy) */
    size_t num_frames;  /* number of stereo frames */
    size_t pos;         /* current frame index */
    float volume;
} sb_slot_t;

/* Biquad filter */
typedef struct {
    float b0, b1, b2, a1, a2;
    float z1, z2;
} biquad_t;

static inline float biquad_process(biquad_t *f, float x) {
    float y = f->b0 * x + f->z1;
    f->z1 = f->b1 * x - f->a1 * y + f->z2;
    f->z2 = f->b2 * x - f->a2 * y;
    return y;
}

static void biquad_low_shelf(biquad_t *f, float freq, float db_gain) {
    float A = powf(10.0f, db_gain / 40.0f);
    float w0 = 2.0f * (float)M_PI * freq / SAMPLE_RATE;
    float cosw = cosf(w0), sinw = sinf(w0);
    float alpha = sinw / sqrtf(2.0f);
    float sqA = 2.0f * sqrtf(A) * alpha;
    float a0 = (A + 1.0f) + (A - 1.0f) * cosw + sqA;
    f->b0 = (A * ((A + 1.0f) - (A - 1.0f) * cosw + sqA)) / a0;
    f->b1 = (2.0f * A * ((A - 1.0f) - (A + 1.0f) * cosw)) / a0;
    f->b2 = (A * ((A + 1.0f) - (A - 1.0f) * cosw - sqA)) / a0;
    f->a1 = (-2.0f * ((A - 1.0f) + (A + 1.0f) * cosw)) / a0;
    f->a2 = ((A + 1.0f) + (A - 1.0f) * cosw - sqA) / a0;
}

static void biquad_high_shelf(biquad_t *f, float freq, float db_gain) {
    float A = powf(10.0f, db_gain / 40.0f);
    float w0 = 2.0f * (float)M_PI * freq / SAMPLE_RATE;
    float cosw = cosf(w0), sinw = sinf(w0);
    float alpha = sinw / sqrtf(2.0f);
    float sqA = 2.0f * sqrtf(A) * alpha;
    float a0 = (A + 1.0f) - (A - 1.0f) * cosw + sqA;
    f->b0 = (A * ((A + 1.0f) + (A - 1.0f) * cosw + sqA)) / a0;
    f->b1 = (-2.0f * A * ((A - 1.0f) + (A + 1.0f) * cosw)) / a0;
    f->b2 = (A * ((A + 1.0f) + (A - 1.0f) * cosw - sqA)) / a0;
    f->a1 = (2.0f * ((A - 1.0f) - (A + 1.0f) * cosw)) / a0;
    f->a2 = ((A + 1.0f) - (A - 1.0f) * cosw - sqA) / a0;
}

static void biquad_bandpass(biquad_t *f, float freq, float Q) {
    float w0 = 2.0f * (float)M_PI * freq / SAMPLE_RATE;
    float cosw = cosf(w0), sinw = sinf(w0);
    float alpha = sinw / (2.0f * Q);
    float a0 = 1.0f + alpha;
    f->b0 = alpha / a0;
    f->b1 = 0.0f;
    f->b2 = -alpha / a0;
    f->a1 = (-2.0f * cosw) / a0;
    f->a2 = (1.0f - alpha) / a0;
}

static void biquad_highpass(biquad_t *f, float freq, float Q) {
    float w0 = 2.0f * (float)M_PI * freq / SAMPLE_RATE;
    float cosw = cosf(w0), sinw = sinf(w0);
    float alpha = sinw / (2.0f * Q);
    float a0 = 1.0f + alpha;
    f->b0 = ((1.0f + cosw) * 0.5f) / a0;
    f->b1 = -(1.0f + cosw) / a0;
    f->b2 = ((1.0f + cosw) * 0.5f) / a0;
    f->a1 = (-2.0f * cosw) / a0;
    f->a2 = (1.0f - alpha) / a0;
}

static void biquad_notch(biquad_t *f, float freq, float Q) {
    float w0 = 2.0f * (float)M_PI * freq / SAMPLE_RATE;
    float cosw = cosf(w0), sinw = sinf(w0);
    float alpha = sinw / (2.0f * Q);
    float a0 = 1.0f + alpha;
    f->b0 = 1.0f / a0;
    f->b1 = (-2.0f * cosw) / a0;
    f->b2 = 1.0f / a0;
    f->a1 = (-2.0f * cosw) / a0;
    f->a2 = (1.0f - alpha) / a0;
}

static void biquad_peaking(biquad_t *f, float freq, float Q, float db_gain) {
    float A = powf(10.0f, db_gain / 40.0f);
    float w0 = 2.0f * (float)M_PI * freq / SAMPLE_RATE;
    float cosw = cosf(w0), sinw = sinf(w0);
    float alpha = sinw / (2.0f * Q);
    float a0 = 1.0f + alpha / A;
    f->b0 = (1.0f + alpha * A) / a0;
    f->b1 = (-2.0f * cosw) / a0;
    f->b2 = (1.0f - alpha * A) / a0;
    f->a1 = (-2.0f * cosw) / a0;
    f->a2 = (1.0f - alpha / A) / a0;
}

/* WSOLA Pitch Shifter state */
#define WSOLA_IN_RING 16384
#define WSOLA_STRETCH_RING 16384
#define WSOLA_WIN 1024
#define WSOLA_SYN_HOP 256
#define WSOLA_SEARCH 96

typedef struct {
    float in_ring[WSOLA_IN_RING];
    float stretch_ring[WSOLA_STRETCH_RING];
    float hann[WSOLA_WIN];
    int64_t in_write;
    double in_ana_pos;
    int64_t prev_best_pos;
    int64_t stretch_write;
    double stretch_read;
    int initialized;
} wsola_t;

static void wsola_init(wsola_t *w) {
    memset(w, 0, sizeof(*w));
    for (int i = 0; i < WSOLA_WIN; i++) {
        w->hann[i] = 0.5f * (1.0f - cosf(2.0f * (float)M_PI * i / (float)WSOLA_WIN));
    }
    w->in_write = 2048;
    w->in_ana_pos = 512.0;
    w->prev_best_pos = 512;
    w->stretch_write = 512;
    w->stretch_read = 512.0;
    w->initialized = 1;
}

static void wsola_process(wsola_t *w, const float *in, float *out, int n, float ratio) {
    if (!w->initialized) wsola_init(w);
    if (ratio < 0.45f) ratio = 0.45f;
    if (ratio > 2.25f) ratio = 2.25f;

    /* 1. Push input samples into input ring */
    for (int i = 0; i < n; i++) {
        w->in_ring[w->in_write & (WSOLA_IN_RING - 1)] = in[i];
        w->in_write++;
    }

    /* 2. Synthesize stretched frames as needed by resampler */
    double needed_stretch = w->stretch_read + (double)n * (double)ratio + 8.0;
    int guard = 0;
    while ((double)w->stretch_write < needed_stretch && guard < 16) {
        guard++;
        /* Clamp analysis position safely behind in_write */
        double min_pos = (double)(w->in_write - 4096);
        double max_pos = (double)(w->in_write - WSOLA_WIN - WSOLA_SEARCH - 8);
        if (w->in_ana_pos < min_pos) w->in_ana_pos = min_pos;
        if (w->in_ana_pos > max_pos) w->in_ana_pos = max_pos;

        int64_t target = (int64_t)llround(w->in_ana_pos);
        int64_t nat = w->prev_best_pos + WSOLA_SYN_HOP;
        if (nat < w->in_write - 6000) nat = target;
        if (nat > w->in_write - WSOLA_SYN_HOP - 8) nat = target;

        /* Cross-correlation search (step=2 for speed, ~12k MACs) */
        int best_delta = 0;
        float best_score = -1e30f;
        const int corr_len = WSOLA_SYN_HOP;
        for (int d = -WSOLA_SEARCH; d <= WSOLA_SEARCH; d += 2) {
            int64_t cand = target + d;
            float num = 0.0f, e1 = 1e-9f, e2 = 1e-9f;
            for (int k = 0; k < corr_len; k += 2) {
                float a = w->in_ring[(nat + k) & (WSOLA_IN_RING - 1)];
                float b = w->in_ring[(cand + k) & (WSOLA_IN_RING - 1)];
                num += a * b;
                e1 += a * a;
                e2 += b * b;
            }
            float score = num / sqrtf(e1 * e2);
            if (score > best_score) {
                best_score = score;
                best_delta = d;
            }
        }

        int64_t chosen = target + best_delta;
        /* Clear ahead in stretch_ring for overlap-add */
        for (int i = 0; i < WSOLA_SYN_HOP; i++) {
            w->stretch_ring[(w->stretch_write + WSOLA_WIN - WSOLA_SYN_HOP + i) & (WSOLA_STRETCH_RING - 1)] = 0.0f;
        }
        /* Overlap-add Hann-windowed frame (4x overlap => sum of Hann is 2.0) */
        for (int i = 0; i < WSOLA_WIN; i++) {
            float s = w->in_ring[(chosen + i) & (WSOLA_IN_RING - 1)];
            w->stretch_ring[(w->stretch_write + i) & (WSOLA_STRETCH_RING - 1)] += s * w->hann[i] * 0.5f;
        }

        w->prev_best_pos = chosen;
        w->stretch_write += WSOLA_SYN_HOP;
        w->in_ana_pos += (double)WSOLA_SYN_HOP / (double)ratio;
    }

    /* 3. Resample stretched buffer via cubic Catmull-Rom interpolation */
    for (int i = 0; i < n; i++) {
        int64_t idx = (int64_t)floor(w->stretch_read);
        float frac = (float)(w->stretch_read - (double)idx);

        float y0 = w->stretch_ring[(idx - 1) & (WSOLA_STRETCH_RING - 1)];
        float y1 = w->stretch_ring[(idx) & (WSOLA_STRETCH_RING - 1)];
        float y2 = w->stretch_ring[(idx + 1) & (WSOLA_STRETCH_RING - 1)];
        float y3 = w->stretch_ring[(idx + 2) & (WSOLA_STRETCH_RING - 1)];

        float c0 = y1;
        float c1 = 0.5f * (y2 - y0);
        float c2 = y0 - 2.5f * y1 + 2.0f * y2 - 0.5f * y3;
        float c3 = 0.5f * (y3 - y0) + 1.5f * (y1 - y2);

        out[i] = ((c3 * frac + c2) * frac + c1) * frac + c0;
        w->stretch_read += (double)ratio;
    }
}

/* Cepstral Real-Time Formant Shifter (N=1024, hop=256 == BLOCK_SIZE) */
#define FMT_N 1024
#define FMT_HOP 256
#define FMT_LOG2N 10

typedef struct {
    float in_buf[FMT_N];
    float out_buf[FMT_N];
    float win_a[FMT_N];
    float win_s[FMT_N];
    float lifter[FMT_N];
    float cos_tbl[FMT_N / 2];
    float sin_tbl[FMT_N / 2];
    int bitrev[FMT_N];
    int initialized;
} formant_shifter_t;

static void formant_init(formant_shifter_t *fs) {
    memset(fs, 0, sizeof(*fs));
    for (int i = 0; i < FMT_N; i++) {
        float w = sinf((float)M_PI * ((float)i + 0.5f) / (float)FMT_N);
        fs->win_a[i] = w;
        fs->win_s[i] = 0.5f * w; /* 4x overlap of sin^2 = 2.0 -> 0.5*2.0 = 1.0 */

        int r = 0;
        for (int b = 0; b < FMT_LOG2N; b++) {
            if (i & (1 << b)) r |= (1 << (FMT_LOG2N - 1 - b));
        }
        fs->bitrev[i] = r;
    }
    for (int i = 0; i < FMT_N / 2; i++) {
        float ang = -2.0f * (float)M_PI * (float)i / (float)FMT_N;
        fs->cos_tbl[i] = cosf(ang);
        fs->sin_tbl[i] = sinf(ang);
    }
    /* Smooth cepstral lifter (keep quefrencies <= 28, cosine taper to 44) */
    const int q_pass = 28;
    const int q_cut = 44;
    for (int i = 0; i < FMT_N; i++) {
        int q = (i <= FMT_N / 2) ? i : (FMT_N - i);
        if (q <= q_pass) {
            fs->lifter[i] = 1.0f;
        } else if (q < q_cut) {
            float t = (float)(q - q_pass) / (float)(q_cut - q_pass);
            fs->lifter[i] = 0.5f * (1.0f + cosf((float)M_PI * t));
        } else {
            fs->lifter[i] = 0.0f;
        }
    }
    fs->initialized = 1;
}

static void fft_1024(const formant_shifter_t *fs, float *re, float *im, int inverse) {
    for (int i = 0; i < FMT_N; i++) {
        int j = fs->bitrev[i];
        if (i < j) {
            float tr = re[i]; re[i] = re[j]; re[j] = tr;
            float ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
    }
    float dir = inverse ? -1.0f : 1.0f;
    for (int len = 2; len <= FMT_N; len <<= 1) {
        int half = len >> 1;
        int step = FMT_N / len;
        for (int i = 0; i < FMT_N; i += len) {
            for (int k = 0; k < half; k++) {
                int idx = k * step;
                float wr = fs->cos_tbl[idx];
                float wi = dir * fs->sin_tbl[idx];
                int i1 = i + k;
                int i2 = i1 + half;
                float tr = wr * re[i2] - wi * im[i2];
                float ti = wr * im[i2] + wi * re[i2];
                re[i2] = re[i1] - tr;
                im[i2] = im[i1] - ti;
                re[i1] += tr;
                im[i1] += ti;
            }
        }
    }
    if (inverse) {
        const float invN = 1.0f / (float)FMT_N;
        for (int i = 0; i < FMT_N; i++) {
            re[i] *= invN;
            im[i] *= invN;
        }
    }
}

static void formant_process(formant_shifter_t *fs, const float *in, float *out, int n, float fmt_ratio) {
    if (!fs->initialized) formant_init(fs);
    if (n != FMT_HOP) {
        memcpy(out, in, sizeof(float) * n);
        return;
    }
    if (fmt_ratio < 0.5f) fmt_ratio = 0.5f;
    if (fmt_ratio > 2.0f) fmt_ratio = 2.0f;

    /* Shift input buffer and append new hop */
    memmove(fs->in_buf, fs->in_buf + FMT_HOP, sizeof(float) * (FMT_N - FMT_HOP));
    memcpy(fs->in_buf + (FMT_N - FMT_HOP), in, sizeof(float) * FMT_HOP);

    float re[FMT_N], im[FMT_N];
    for (int i = 0; i < FMT_N; i++) {
        re[i] = fs->in_buf[i] * fs->win_a[i];
        im[i] = 0.0f;
    }

    if (fabsf(fmt_ratio - 1.0f) > 0.01f) {
        fft_1024(fs, re, im, 0);

        float cep_re[FMT_N], cep_im[FMT_N];
        for (int k = 0; k <= FMT_N / 2; k++) {
            float mag = sqrtf(re[k] * re[k] + im[k] * im[k]);
            float lm = logf(mag + 1e-5f);
            cep_re[k] = lm;
            cep_im[k] = 0.0f;
            if (k > 0 && k < FMT_N / 2) {
                cep_re[FMT_N - k] = lm;
                cep_im[FMT_N - k] = 0.0f;
            }
        }

        /* Real cepstrum via IFFT -> lifter -> smooth log-envelope via FFT */
        fft_1024(fs, cep_re, cep_im, 1);
        for (int i = 0; i < FMT_N; i++) {
            cep_re[i] *= fs->lifter[i];
            cep_im[i] = 0.0f;
        }
        fft_1024(fs, cep_re, cep_im, 0);

        float log_env[FMT_N / 2 + 1];
        for (int k = 0; k <= FMT_N / 2; k++) {
            float v = cep_re[k];
            if (v < -14.0f) v = -14.0f;
            if (v > 6.0f) v = 6.0f;
            log_env[k] = v;
        }

        /* Apply warped spectral envelope ratio to original spectrum */
        for (int k = 0; k <= FMT_N / 2; k++) {
            float sk = (float)k / fmt_ratio;
            float w_le;
            if (sk <= (float)(FMT_N / 2 - 1)) {
                int k0 = (int)sk;
                float frac = sk - (float)k0;
                w_le = log_env[k0] * (1.0f - frac) + log_env[k0 + 1] * frac;
            } else {
                float over = sk - (float)(FMT_N / 2);
                w_le = log_env[FMT_N / 2] - 0.035f * over;
                if (w_le < -14.0f) w_le = -14.0f;
            }
            float g = expf(w_le - log_env[k]);
            if (g < 0.12f) g = 0.12f;
            if (g > 4.5f) g = 4.5f;
            re[k] *= g;
            im[k] *= g;
            if (k > 0 && k < FMT_N / 2) {
                re[FMT_N - k] = re[k];
                im[FMT_N - k] = -im[k];
            }
        }
        im[0] = 0.0f;
        im[FMT_N / 2] = 0.0f;

        fft_1024(fs, re, im, 1);
    } else {
        /* Bypass FFT when fmt_ratio == 1.0 (still run windowed OLA for matched delay) */
        for (int i = 0; i < FMT_N; i++) {
            re[i] = fs->in_buf[i] * fs->win_a[i];
        }
    }

    for (int i = 0; i < FMT_N; i++) {
        fs->out_buf[i] += re[i] * fs->win_s[i];
    }
    memcpy(out, fs->out_buf, sizeof(float) * FMT_HOP);
    memmove(fs->out_buf, fs->out_buf + FMT_HOP, sizeof(float) * (FMT_N - FMT_HOP));
    memset(fs->out_buf + (FMT_N - FMT_HOP), 0, sizeof(float) * FMT_HOP);
}

/* Real-Time Slow-Motion Speech Time-Stretcher (WSOLA + Silence Catch-up) */
#define SLOMO_IN_RING (1 << 20)
#define SLOMO_IN_MASK (SLOMO_IN_RING - 1)
#define SLOMO_OUT_RING 4096
#define SLOMO_OUT_MASK (SLOMO_OUT_RING - 1)
#define SLOMO_WIN 1024
#define SLOMO_SYN_HOP 256
#define SLOMO_SEARCH 96

typedef struct {
    float in_ring[SLOMO_IN_RING];
    float out_ring[SLOMO_OUT_RING];
    float hann[SLOMO_WIN];
    int64_t in_write;
    double in_ana_pos;
    int64_t prev_best_pos;
    int64_t out_write;
    int64_t live_silent;
    float cur_speed;
    int was_active;
    int initialized;
} slomo_t;

static void slomo_init(slomo_t *sm) {
    memset(sm->out_ring, 0, sizeof(sm->out_ring));
    memset(sm->in_ring, 0, 8192 * sizeof(float));
    for (int i = 0; i < SLOMO_WIN; i++) {
        sm->hann[i] = 0.5f * (1.0f - cosf(2.0f * (float)M_PI * i / (float)SLOMO_WIN));
    }
    sm->in_write = 4096;
    sm->in_ana_pos = 2048.0;
    sm->prev_best_pos = 2048;
    sm->out_write = 0;
    sm->live_silent = 0;
    sm->cur_speed = 1.0f;
    sm->was_active = 0;
    sm->initialized = 1;
}

static void slomo_process(slomo_t *sm, const float *in, float *out, int n, float speed, float gate_thresh) {
    if (!sm->initialized) slomo_init(sm);
    if (n != SLOMO_SYN_HOP) {
        memcpy(out, in, sizeof(float) * n);
        return;
    }
    if (speed < 0.35f) speed = 0.35f;
    if (speed > 1.0f) speed = 1.0f;

    float in_peak = 0.0f;
    for (int i = 0; i < n; i++) {
        float v = in[i];
        sm->in_ring[sm->in_write & SLOMO_IN_MASK] = v;
        sm->in_write++;
        float a = fabsf(v);
        if (a > in_peak) in_peak = a;
    }

    float thresh = (gate_thresh > 0.0045f) ? gate_thresh : 0.0045f;
    if (in_peak < thresh) {
        sm->live_silent += n;
    } else {
        sm->live_silent = 0;
    }

    int64_t ana_i = (int64_t)llround(sm->in_ana_pos);
    float ana_peak = 0.0f;
    for (int k = 0; k < SLOMO_WIN + 512; k += 4) {
        float a = fabsf(sm->in_ring[(ana_i + k) & SLOMO_IN_MASK]);
        if (a > ana_peak) ana_peak = a;
    }

    const double min_lag = (double)(SLOMO_WIN + SLOMO_SEARCH + 256);
    const double max_lag = (double)(SLOMO_IN_RING - SAMPLE_RATE * 2);
    double lag = (double)sm->in_write - sm->in_ana_pos;

    float target_speed;
    if (lag <= min_lag + 64.0) {
        target_speed = (ana_peak < 0.0045f) ? 1.0f : speed;
    } else if (lag > max_lag) {
        target_speed = 1.15f;
    } else if (ana_peak < 0.0040f && sm->live_silent > 14400) {
        target_speed = 2.6f;
    } else {
        target_speed = speed;
    }
    sm->cur_speed += (target_speed - sm->cur_speed) * 0.25f;

    int64_t min_target = sm->in_write - SLOMO_IN_RING + SLOMO_SEARCH + 16;
    int64_t max_target = sm->in_write - SLOMO_WIN - SLOMO_SEARCH - 8;
    int64_t target = ana_i;
    if (target < min_target) target = min_target;
    if (target > max_target) target = max_target;

    int64_t nat = sm->prev_best_pos + SLOMO_SYN_HOP;
    if (nat < min_target || nat > max_target) nat = target;

    int best_delta = 0;
    float best_score = -1e30f;
    for (int d = -SLOMO_SEARCH; d <= SLOMO_SEARCH; d += 2) {
        int64_t cand = target + d;
        float num = 0.0f, e1 = 1e-9f, e2 = 1e-9f;
        for (int k = 0; k < SLOMO_SYN_HOP; k += 2) {
            float a = sm->in_ring[(nat + k) & SLOMO_IN_MASK];
            float b = sm->in_ring[(cand + k) & SLOMO_IN_MASK];
            num += a * b;
            e1 += a * a;
            e2 += b * b;
        }
        float score = num / sqrtf(e1 * e2);
        if (score > best_score) {
            best_score = score;
            best_delta = d;
        }
    }

    int64_t chosen = target + best_delta;
    for (int i = 0; i < SLOMO_SYN_HOP; i++) {
        sm->out_ring[(sm->out_write + SLOMO_WIN - SLOMO_SYN_HOP + i) & SLOMO_OUT_MASK] = 0.0f;
    }
    for (int i = 0; i < SLOMO_WIN; i++) {
        float s = sm->in_ring[(chosen + i) & SLOMO_IN_MASK];
        sm->out_ring[(sm->out_write + i) & SLOMO_OUT_MASK] += s * sm->hann[i] * 0.5f;
    }
    for (int i = 0; i < SLOMO_SYN_HOP; i++) {
        out[i] = sm->out_ring[(sm->out_write + i) & SLOMO_OUT_MASK];
    }

    sm->prev_best_pos = chosen;
    sm->out_write += SLOMO_SYN_HOP;
    sm->in_ana_pos += (double)SLOMO_SYN_HOP * (double)sm->cur_speed;
    if (sm->in_ana_pos > (double)sm->in_write - min_lag) {
        sm->in_ana_pos = (double)sm->in_write - min_lag;
    }
    sm->was_active = 1;
}

/* Delay / Reverb / Robot / Chorus buffers */
#define COMB_ROBOT_LEN 360
#define CHORUS_BUF_LEN 4096
#define REVERB_C1 1427
#define REVERB_C2 1783
#define REVERB_C3 1973
#define REVERB_C4 2099
#define REVERB_A1 241
#define REVERB_A2 83
#define ECHO_LEN 7200

typedef struct {
    slomo_t slomo;
    wsola_t wsola;
    formant_shifter_t formant;
    biquad_t hum_hpf1;
    biquad_t hum_hpf2;
    biquad_t hum_n50;
    biquad_t hum_n100;
    biquad_t hum_n150;
    biquad_t hum_n250;
    biquad_t hum_n350;
    biquad_t low_shelf;
    biquad_t high_shelf;
    biquad_t radio_bp;
    biquad_t nasal_chest;
    biquad_t nasal_mid;
    biquad_t nasal_air_cut;
    float last_bass;
    float last_treble;

    float gate_env;
    float gate_gain;
    int gate_hold_left;
    float nasal_dc;

    /* Robot */
    double robot_phase;
    float robot_comb[COMB_ROBOT_LEN];
    int robot_comb_pos;

    /* Chorus */
    float chorus_buf[CHORUS_BUF_LEN];
    int chorus_pos;
    double chorus_lfo1;
    double chorus_lfo2;

    /* Reverb + Echo */
    float rc1[REVERB_C1], rc2[REVERB_C2], rc3[REVERB_C3], rc4[REVERB_C4];
    int p1, p2, p3, p4;
    float ap1[REVERB_A1], ap2[REVERB_A2];
    int pa1, pa2;
    float echo_buf[ECHO_LEN];
    int echo_pos;
} dsp_state_t;

/* Engine context */
typedef struct {
    pthread_t thread;
    pthread_mutex_t lock;
    volatile int running;
    volatile int restart_devices;

    char mic_dev[256];
    char vmic_sink[256];
    char monitor_sink[256];

    dsp_params_t params;
    dsp_state_t dsp;

    sb_slot_t slots[MAX_SLOTS];
    int next_slot_id;

    /* Real-time VU levels (0..1) */
    volatile float mic_level;
    volatile float sb_level;
    volatile float out_level;

    /* Async monitor ring buffer */
    pthread_mutex_t mon_lock;
    pthread_cond_t mon_cond;
    float mon_ring[MON_RING_FRAMES * 2];
    size_t mon_write_pos;
    size_t mon_read_pos;
    volatile int mon_active;
    char mon_dev_cur[256];

    /* Clean mic clip recorder (for AI voice conversion APIs) */
    pthread_mutex_t rec_lock;
    int rec_active;
    float *rec_buf;
    size_t rec_len;
    size_t rec_cap;

    char last_error[256];
} engine_t;

static engine_t g_eng;
static int g_eng_init = 0;

static void init_dsp_state(dsp_state_t *s) {
    memset(s, 0, sizeof(*s));
    slomo_init(&s->slomo);
    wsola_init(&s->wsola);
    formant_init(&s->formant);
    biquad_highpass(&s->hum_hpf1, 90.0f, 0.7071f);
    biquad_highpass(&s->hum_hpf2, 90.0f, 0.7071f);
    biquad_notch(&s->hum_n50, 50.0f, 5.0f);
    biquad_notch(&s->hum_n100, 100.0f, 8.0f);
    biquad_notch(&s->hum_n150, 150.0f, 8.0f);
    biquad_notch(&s->hum_n250, 250.0f, 10.0f);
    biquad_notch(&s->hum_n350, 350.0f, 12.0f);
    biquad_low_shelf(&s->low_shelf, 220.0f, 0.0f);
    biquad_high_shelf(&s->high_shelf, 3200.0f, 0.0f);
    biquad_bandpass(&s->radio_bp, 1350.0f, 1.4f);
    biquad_peaking(&s->nasal_chest, 190.0f, 1.3f, 5.0f);
    biquad_peaking(&s->nasal_mid, 780.0f, 1.8f, 6.5f);
    biquad_high_shelf(&s->nasal_air_cut, 3000.0f, -5.0f);
    s->last_bass = 0.0f;
    s->last_treble = 0.0f;
    s->gate_gain = 1.0f;
    s->gate_hold_left = 0;
}

static inline float comb_step(float *buf, int len, int *pos, float in, float fb) {
    float delayed = buf[*pos];
    buf[*pos] = in + delayed * fb;
    *pos = (*pos + 1) % len;
    return delayed;
}

static inline float allpass_step(float *buf, int len, int *pos, float in, float g) {
    float bufout = buf[*pos];
    float out = -in + bufout;
    buf[*pos] = in + bufout * g;
    *pos = (*pos + 1) % len;
    return out;
}

static void process_dsp_block(dsp_state_t *s, const dsp_params_t *p, const float *in, float *out, int n) {
    float clean[BLOCK_SIZE];
    float buf[BLOCK_SIZE];
    float pitched[BLOCK_SIZE];

    /* 0. Clean 50Hz/100Hz/150Hz/250Hz/350Hz electrical hum & DC/rumble */
    float rms = 0.0f;
    for (int i = 0; i < n; i++) {
        float x = in[i];
        x = biquad_process(&s->hum_hpf1, x);
        x = biquad_process(&s->hum_hpf2, x);
        x = biquad_process(&s->hum_n50, x);
        x = biquad_process(&s->hum_n100, x);
        x = biquad_process(&s->hum_n150, x);
        x = biquad_process(&s->hum_n250, x);
        x = biquad_process(&s->hum_n350, x);
        clean[i] = x;
        rms += x * x;
    }
    rms = sqrtf(rms / (float)n);

    /* 1. Per-sample smoothed Noise Gate + Input gain */
    float target;
    if (p->noise_gate > 0.0005f) {
        if (rms >= p->noise_gate) {
            s->gate_hold_left = 7200; /* 150 ms hold */
            target = 1.0f;
        } else if (s->gate_hold_left > 0) {
            s->gate_hold_left -= n;
            target = 1.0f;
        } else {
            target = 0.0f;
        }
        for (int i = 0; i < n; i++) {
            float coeff = (target > s->gate_gain) ? 0.015f : 0.0008f;
            s->gate_gain += (target - s->gate_gain) * coeff;
            buf[i] = clean[i] * p->mic_gain * s->gate_gain;
        }
    } else {
        s->gate_hold_left = 0;
        s->gate_gain = 1.0f;
        for (int i = 0; i < n; i++) {
            buf[i] = clean[i] * p->mic_gain;
        }
    }

    if (!p->enabled) {
        for (int i = 0; i < n; i++) {
            out[i] = tanhf(buf[i]);
        }
        return;
    }

    /* 2a. Slow-Motion Time-Stretch */
    if (p->slomo_speed > 0.01f && p->slomo_speed < 0.98f) {
        slomo_process(&s->slomo, buf, pitched, n, p->slomo_speed, p->noise_gate);
        memcpy(buf, pitched, sizeof(float) * n);
    } else if (s->slomo.was_active) {
        slomo_init(&s->slomo);
    }

    /* 2b. Pitch shift + Independent Formant shift */
    float pitch_ratio = powf(2.0f, p->pitch_semitones / 12.0f);
    if (fabsf(p->pitch_semitones) >= 0.05f) {
        wsola_process(&s->wsola, buf, pitched, n, pitch_ratio);
        memcpy(buf, pitched, sizeof(float) * n);
    }

    float target_fmt_ratio = powf(2.0f, p->formant_semitones / 12.0f);
    float rel_fmt_ratio = target_fmt_ratio / pitch_ratio;
    if (fabsf(p->pitch_semitones) >= 0.05f || fabsf(p->formant_semitones) >= 0.05f) {
        if (fabsf(rel_fmt_ratio - 1.0f) >= 0.015f) {
            formant_process(&s->formant, buf, pitched, n, rel_fmt_ratio);
            memcpy(buf, pitched, sizeof(float) * n);
        }
    }

    /* 3. Update EQ shelves if changed */
    if (fabsf(p->bass_gain - s->last_bass) > 0.005f) {
        biquad_low_shelf(&s->low_shelf, 220.0f, p->bass_gain * 12.0f);
        s->last_bass = p->bass_gain;
    }
    if (fabsf(p->treble_gain - s->last_treble) > 0.005f) {
        biquad_high_shelf(&s->high_shelf, 3200.0f, p->treble_gain * 12.0f);
        s->last_treble = p->treble_gain;
    }

    /* 4. Per-sample FX chain */
    double rob_inc = 2.0 * M_PI * (double)p->robot_freq / (double)SAMPLE_RATE;
    double lfo1_inc = 2.0 * M_PI * 1.4 / (double)SAMPLE_RATE;
    double lfo2_inc = 2.0 * M_PI * 2.3 / (double)SAMPLE_RATE;

    for (int i = 0; i < n; i++) {
        float x = buf[i];

        /* Tone EQ */
        if (fabsf(p->bass_gain) > 0.01f) x = biquad_process(&s->low_shelf, x);
        if (fabsf(p->treble_gain) > 0.01f) x = biquad_process(&s->high_shelf, x);

        /* Nasal / Cartoon formant EQ (Peter Griffin style + warm even-harmonic throat grit) */
        if (p->nasal_mix > 0.01f) {
            float raw_ns = x + 0.20f * x * x;
            s->nasal_dc = s->nasal_dc * 0.995f + raw_ns * 0.005f;
            float ns = raw_ns - s->nasal_dc;
            ns = biquad_process(&s->nasal_chest, ns);
            ns = biquad_process(&s->nasal_mid, ns);
            ns = biquad_process(&s->nasal_air_cut, ns);
            x = x * (1.0f - p->nasal_mix) + ns * p->nasal_mix;
        }

        /* Radio / Walkie-talkie bandpass */
        if (p->radio_mix > 0.01f) {
            float bp = biquad_process(&s->radio_bp, x) * 1.9f;
            x = x * (1.0f - p->radio_mix) + bp * p->radio_mix;
        }

        /* Robot: Ring modulator + tight metallic comb */
        if (p->robot_mix > 0.01f) {
            float mod = sinf((float)s->robot_phase);
            s->robot_phase += rob_inc;
            if (s->robot_phase > 2.0 * M_PI) s->robot_phase -= 2.0 * M_PI;

            float ring = x * (0.35f + 0.85f * mod);
            float comb = s->robot_comb[s->robot_comb_pos];
            s->robot_comb[s->robot_comb_pos] = ring + comb * 0.62f;
            s->robot_comb_pos = (s->robot_comb_pos + 1) % COMB_ROBOT_LEN;

            float rob = 0.55f * ring + 0.45f * comb;
            x = x * (1.0f - p->robot_mix) + rob * p->robot_mix;
        }

        /* Chorus / Demon layer */
        if (p->chorus_mix > 0.01f) {
            s->chorus_buf[s->chorus_pos] = x;
            float d1 = 580.0f + 160.0f * sinf((float)s->chorus_lfo1);
            float d2 = 1050.0f + 220.0f * sinf((float)s->chorus_lfo2);
            s->chorus_lfo1 += lfo1_inc;
            s->chorus_lfo2 += lfo2_inc;
            if (s->chorus_lfo1 > 2.0 * M_PI) s->chorus_lfo1 -= 2.0 * M_PI;
            if (s->chorus_lfo2 > 2.0 * M_PI) s->chorus_lfo2 -= 2.0 * M_PI;

            int idx1 = (s->chorus_pos - (int)d1 + CHORUS_BUF_LEN) & (CHORUS_BUF_LEN - 1);
            int idx2 = (s->chorus_pos - (int)d2 + CHORUS_BUF_LEN) & (CHORUS_BUF_LEN - 1);
            s->chorus_pos = (s->chorus_pos + 1) & (CHORUS_BUF_LEN - 1);

            float ch = 0.5f * (s->chorus_buf[idx1] + s->chorus_buf[idx2]);
            x = x + ch * p->chorus_mix * 0.75f;
        }

        /* Distortion / Saturation */
        if (p->drive > 0.01f) {
            float drv = 1.0f + p->drive * 16.0f;
            float sat = tanhf(x * drv) / tanhf(1.0f + p->drive * 3.5f);
            x = x * (1.0f - p->drive * 0.85f) + sat * (p->drive * 0.85f);
        }

        /* Cave Reverb + Slapback Echo */
        if (p->reverb_mix > 0.01f) {
            float fb = 0.72f + 0.14f * p->reverb_mix;
            float c = (comb_step(s->rc1, REVERB_C1, &s->p1, x, fb) +
                       comb_step(s->rc2, REVERB_C2, &s->p2, x, fb) +
                       comb_step(s->rc3, REVERB_C3, &s->p3, x, fb) +
                       comb_step(s->rc4, REVERB_C4, &s->p4, x, fb)) * 0.25f;
            float rev = allpass_step(s->ap1, REVERB_A1, &s->pa1, c, 0.5f);
            rev = allpass_step(s->ap2, REVERB_A2, &s->pa2, rev, 0.5f);

            float ech = s->echo_buf[s->echo_pos];
            s->echo_buf[s->echo_pos] = x + ech * 0.35f;
            s->echo_pos = (s->echo_pos + 1) % ECHO_LEN;

            float wet = rev * 0.7f + ech * 0.4f;
            x = x * (1.0f - 0.35f * p->reverb_mix) + wet * (p->reverb_mix * 0.95f);
        }

        /* Soft safety limiter */
        out[i] = tanhf(x);
    }
}

static void* mon_thread_fn(void *arg) {
    (void)arg;
    pa_sample_spec ss_stereo = { PA_SAMPLE_FLOAT32LE, SAMPLE_RATE, 2 };
    pa_buffer_attr play_attr;
    play_attr.maxlength = (uint32_t)-1;
    play_attr.tlength = BLOCK_SIZE * 2 * sizeof(float) * 4;
    play_attr.prebuf = (uint32_t)-1;
    play_attr.minreq = BLOCK_SIZE * 2 * sizeof(float);
    play_attr.fragsize = (uint32_t)-1;

    char mon_dev[256];
    pthread_mutex_lock(&g_eng.mon_lock);
    strncpy(mon_dev, g_eng.mon_dev_cur, sizeof(mon_dev) - 1);
    mon_dev[sizeof(mon_dev) - 1] = 0;
    pthread_mutex_unlock(&g_eng.mon_lock);

    int err = 0;
    const char *o_arg = mon_dev[0] ? mon_dev : NULL;
    void *s_mon = p_pa_simple_new(NULL, "SesDegistirici", PA_STREAM_PLAYBACK, o_arg, "LocalMonitor", &ss_stereo, NULL, &play_attr, &err);
    if (!s_mon) return NULL;

    float block[BLOCK_SIZE * 2];
    while (1) {
        pthread_mutex_lock(&g_eng.mon_lock);
        while (g_eng.mon_active && (g_eng.mon_write_pos - g_eng.mon_read_pos) < BLOCK_SIZE) {
            pthread_cond_wait(&g_eng.mon_cond, &g_eng.mon_lock);
        }
        if (!g_eng.mon_active) {
            pthread_mutex_unlock(&g_eng.mon_lock);
            break;
        }
        size_t avail = g_eng.mon_write_pos - g_eng.mon_read_pos;
        if (avail > BLOCK_SIZE * 6) {
            g_eng.mon_read_pos = g_eng.mon_write_pos - BLOCK_SIZE * 2;
        }
        for (size_t i = 0; i < BLOCK_SIZE; i++) {
            size_t idx = ((g_eng.mon_read_pos + i) & (MON_RING_FRAMES - 1)) * 2;
            block[i * 2] = g_eng.mon_ring[idx];
            block[i * 2 + 1] = g_eng.mon_ring[idx + 1];
        }
        g_eng.mon_read_pos += BLOCK_SIZE;
        pthread_mutex_unlock(&g_eng.mon_lock);

        if (p_pa_simple_write(s_mon, block, sizeof(block), &err) < 0) {
            break;
        }
    }

    p_pa_simple_free(s_mon);
    return NULL;
}

static void* audio_thread_fn(void *arg) {
    (void)arg;
    pa_sample_spec ss_mono = { PA_SAMPLE_FLOAT32LE, SAMPLE_RATE, 1 };
    pa_sample_spec ss_stereo = { PA_SAMPLE_FLOAT32LE, SAMPLE_RATE, 2 };

    pa_buffer_attr rec_attr;
    rec_attr.maxlength = (uint32_t)-1;
    rec_attr.tlength = (uint32_t)-1;
    rec_attr.prebuf = (uint32_t)-1;
    rec_attr.minreq = (uint32_t)-1;
    rec_attr.fragsize = BLOCK_SIZE * sizeof(float);

    pa_buffer_attr play_attr;
    play_attr.maxlength = (uint32_t)-1;
    play_attr.tlength = BLOCK_SIZE * 2 * sizeof(float) * 4;
    play_attr.prebuf = (uint32_t)-1;
    play_attr.minreq = BLOCK_SIZE * 2 * sizeof(float);
    play_attr.fragsize = (uint32_t)-1;

    float mic_in[BLOCK_SIZE];
    float mic_proc[BLOCK_SIZE];
    float sb_vmic[BLOCK_SIZE * 2];
    float sb_mon[BLOCK_SIZE * 2];
    float vmic_out[BLOCK_SIZE * 2];
    float mon_out[BLOCK_SIZE * 2];

    while (g_eng.running) {
        char mic_dev[256], vmic_sink[256], mon_sink[256];
        pthread_mutex_lock(&g_eng.lock);
        strncpy(mic_dev, g_eng.mic_dev, sizeof(mic_dev) - 1);
        mic_dev[sizeof(mic_dev) - 1] = 0;
        strncpy(vmic_sink, g_eng.vmic_sink, sizeof(vmic_sink) - 1);
        vmic_sink[sizeof(vmic_sink) - 1] = 0;
        strncpy(mon_sink, g_eng.monitor_sink, sizeof(mon_sink) - 1);
        mon_sink[sizeof(mon_sink) - 1] = 0;
        g_eng.restart_devices = 0;
        pthread_mutex_unlock(&g_eng.lock);

        int err = 0;
        const char *m_arg = mic_dev[0] ? mic_dev : NULL;
        const char *v_arg = vmic_sink[0] ? vmic_sink : NULL;

        void *s_rec = p_pa_simple_new(NULL, "SesDegistirici", PA_STREAM_RECORD, m_arg, "MicCapture", &ss_mono, NULL, &rec_attr, &err);
        if (!s_rec) {
            snprintf(g_eng.last_error, sizeof(g_eng.last_error), "Mikrofon acilamadi (err=%d)", err);
            usleep(200000);
            continue;
        }

        void *s_vmic = p_pa_simple_new(NULL, "SesDegistirici", PA_STREAM_PLAYBACK, v_arg, "VirtualMicMix", &ss_stereo, NULL, &play_attr, &err);
        if (!s_vmic) {
            snprintf(g_eng.last_error, sizeof(g_eng.last_error), "Sanal mic sink acilamadi (err=%d)", err);
            p_pa_simple_free(s_rec);
            usleep(200000);
            continue;
        }

        pthread_t mon_thread;
        int mon_started = 0;
        pthread_mutex_lock(&g_eng.mon_lock);
        g_eng.mon_write_pos = 0;
        g_eng.mon_read_pos = 0;
        g_eng.mon_active = 1;
        strncpy(g_eng.mon_dev_cur, mon_sink, sizeof(g_eng.mon_dev_cur) - 1);
        g_eng.mon_dev_cur[sizeof(g_eng.mon_dev_cur) - 1] = 0;
        pthread_mutex_unlock(&g_eng.mon_lock);
        if (pthread_create(&mon_thread, NULL, mon_thread_fn, NULL) == 0) {
            mon_started = 1;
        }

        g_eng.last_error[0] = 0;

        while (g_eng.running && !g_eng.restart_devices) {
            if (p_pa_simple_read(s_rec, mic_in, sizeof(mic_in), &err) < 0) {
                snprintf(g_eng.last_error, sizeof(g_eng.last_error), "Mikrofon okuma hatasi (err=%d)", err);
                break;
            }

            dsp_params_t p;
            memset(sb_vmic, 0, sizeof(sb_vmic));
            memset(sb_mon, 0, sizeof(sb_mon));

            pthread_mutex_lock(&g_eng.lock);
            p = g_eng.params;
            for (int s = 0; s < MAX_SLOTS; s++) {
                sb_slot_t *sl = &g_eng.slots[s];
                if (!sl->active) continue;
                float vol = sl->volume * p.sb_master_vol;
                size_t avail = sl->num_frames - sl->pos;
                size_t take = avail < BLOCK_SIZE ? avail : BLOCK_SIZE;
                for (size_t i = 0; i < take; i++) {
                    size_t idx = (sl->pos + i) * 2;
                    float l = sl->pcm[idx] * vol;
                    float r = sl->pcm[idx + 1] * vol;
                    sb_mon[i * 2]     += l;
                    sb_mon[i * 2 + 1] += r;
                    if (!sl->preview_only) {
                        sb_vmic[i * 2]     += l;
                        sb_vmic[i * 2 + 1] += r;
                    }
                }
                sl->pos += take;
                if (sl->pos >= sl->num_frames) {
                    free(sl->pcm);
                    sl->pcm = NULL;
                    sl->active = 0;
                }
            }
            pthread_mutex_unlock(&g_eng.lock);

            /* Process mic DSP */
            process_dsp_block(&g_eng.dsp, &p, mic_in, mic_proc, BLOCK_SIZE);

            /* Append clean mic samples if clip recording is active */
            pthread_mutex_lock(&g_eng.rec_lock);
            if (g_eng.rec_active && g_eng.rec_buf && g_eng.rec_len + BLOCK_SIZE <= g_eng.rec_cap) {
                memcpy(g_eng.rec_buf + g_eng.rec_len, mic_in, sizeof(float) * BLOCK_SIZE);
                g_eng.rec_len += BLOCK_SIZE;
            }
            pthread_mutex_unlock(&g_eng.rec_lock);

            /* Compute VU meters & mix outputs */
            float mic_peak = 0.0f, sb_peak = 0.0f, out_peak = 0.0f;
            for (int i = 0; i < BLOCK_SIZE; i++) {
                float raw_a = fabsf(mic_in[i]);
                if (raw_a > mic_peak) mic_peak = raw_a;

                float mv = p.mic_muted ? 0.0f : mic_proc[i];
                float sl_l = sb_vmic[i * 2];
                float sl_r = sb_vmic[i * 2 + 1];
                float mon_sb_l = sb_mon[i * 2];
                float mon_sb_r = sb_mon[i * 2 + 1];
                float sb_a = fmaxf(fabsf(mon_sb_l), fabsf(mon_sb_r));
                if (sb_a > sb_peak) sb_peak = sb_a;

                float vl = tanhf(mv + sl_l);
                float vr = tanhf(mv + sl_r);
                vmic_out[i * 2] = vl;
                vmic_out[i * 2 + 1] = vr;
                float oa = fmaxf(fabsf(vl), fabsf(vr));
                if (oa > out_peak) out_peak = oa;

                float ml = (p.monitor_voice ? mv : 0.0f) + (p.monitor_soundboard ? mon_sb_l : 0.0f);
                float mr = (p.monitor_voice ? mv : 0.0f) + (p.monitor_soundboard ? mon_sb_r : 0.0f);
                mon_out[i * 2]     = tanhf(ml * p.monitor_vol);
                mon_out[i * 2 + 1] = tanhf(mr * p.monitor_vol);
            }

            g_eng.mic_level = g_eng.mic_level * 0.65f + mic_peak * 0.35f;
            g_eng.sb_level  = g_eng.sb_level * 0.65f + sb_peak * 0.35f;
            g_eng.out_level = g_eng.out_level * 0.65f + out_peak * 0.35f;

            if (p_pa_simple_write(s_vmic, vmic_out, sizeof(vmic_out), &err) < 0) {
                break;
            }
            if (mon_started) {
                pthread_mutex_lock(&g_eng.mon_lock);
                for (size_t i = 0; i < BLOCK_SIZE; i++) {
                    size_t idx = ((g_eng.mon_write_pos + i) & (MON_RING_FRAMES - 1)) * 2;
                    g_eng.mon_ring[idx] = mon_out[i * 2];
                    g_eng.mon_ring[idx + 1] = mon_out[i * 2 + 1];
                }
                g_eng.mon_write_pos += BLOCK_SIZE;
                pthread_cond_signal(&g_eng.mon_cond);
                pthread_mutex_unlock(&g_eng.mon_lock);
            }
        }

        if (mon_started) {
            pthread_mutex_lock(&g_eng.mon_lock);
            g_eng.mon_active = 0;
            pthread_cond_signal(&g_eng.mon_cond);
            pthread_mutex_unlock(&g_eng.mon_lock);
            pthread_join(mon_thread, NULL);
        }
        p_pa_simple_free(s_rec);
        p_pa_simple_free(s_vmic);
        if (g_eng.running && !g_eng.restart_devices) usleep(150000);
    }

    return NULL;
}

/* Public C API exported for Python ctypes */

int eng_start(const char *mic_dev, const char *vmic_sink, const char *monitor_sink) {
    if (load_pulse_lib() < 0) return -1;
    if (!g_eng_init) {
        memset(&g_eng, 0, sizeof(g_eng));
        pthread_mutex_init(&g_eng.lock, NULL);
        pthread_mutex_init(&g_eng.mon_lock, NULL);
        pthread_mutex_init(&g_eng.rec_lock, NULL);
        pthread_cond_init(&g_eng.mon_cond, NULL);
        init_dsp_state(&g_eng.dsp);
        g_eng.params.enabled = 1;
        g_eng.params.mic_gain = 1.0f;
        g_eng.params.robot_freq = 55.0f;
        g_eng.params.slomo_speed = 1.0f;
        g_eng.params.sb_master_vol = 0.85f;
        g_eng.params.monitor_vol = 0.85f;
        g_eng.params.monitor_soundboard = 1;
        g_eng.next_slot_id = 1;
        g_eng_init = 1;
    }

    if (g_eng.running) return 0;

    pthread_mutex_lock(&g_eng.lock);
    if (mic_dev) strncpy(g_eng.mic_dev, mic_dev, sizeof(g_eng.mic_dev) - 1);
    if (vmic_sink) strncpy(g_eng.vmic_sink, vmic_sink, sizeof(g_eng.vmic_sink) - 1);
    if (monitor_sink) strncpy(g_eng.monitor_sink, monitor_sink, sizeof(g_eng.monitor_sink) - 1);
    g_eng.running = 1;
    pthread_mutex_unlock(&g_eng.lock);

    if (pthread_create(&g_eng.thread, NULL, audio_thread_fn, NULL) != 0) {
        g_eng.running = 0;
        return -2;
    }
    return 0;
}

void eng_stop(void) {
    if (!g_eng_init || !g_eng.running) return;
    g_eng.running = 0;
    pthread_join(g_eng.thread, NULL);
    pthread_mutex_lock(&g_eng.lock);
    for (int i = 0; i < MAX_SLOTS; i++) {
        if (g_eng.slots[i].active) {
            free(g_eng.slots[i].pcm);
            g_eng.slots[i].pcm = NULL;
            g_eng.slots[i].active = 0;
        }
    }
    pthread_mutex_unlock(&g_eng.lock);
}

void eng_set_devices(const char *mic_dev, const char *vmic_sink, const char *monitor_sink) {
    if (!g_eng_init) return;
    pthread_mutex_lock(&g_eng.lock);
    if (mic_dev) {
        strncpy(g_eng.mic_dev, mic_dev, sizeof(g_eng.mic_dev) - 1);
        g_eng.mic_dev[sizeof(g_eng.mic_dev) - 1] = 0;
    }
    if (vmic_sink) {
        strncpy(g_eng.vmic_sink, vmic_sink, sizeof(g_eng.vmic_sink) - 1);
        g_eng.vmic_sink[sizeof(g_eng.vmic_sink) - 1] = 0;
    }
    if (monitor_sink) {
        strncpy(g_eng.monitor_sink, monitor_sink, sizeof(g_eng.monitor_sink) - 1);
        g_eng.monitor_sink[sizeof(g_eng.monitor_sink) - 1] = 0;
    }
    g_eng.restart_devices = 1;
    pthread_mutex_unlock(&g_eng.lock);
}

void eng_set_params(const dsp_params_t *p) {
    if (!g_eng_init || !p) return;
    pthread_mutex_lock(&g_eng.lock);
    g_eng.params = *p;
    pthread_mutex_unlock(&g_eng.lock);
}

int eng_play_pcm(const float *stereo_pcm, size_t num_frames, float volume, int preview_only) {
    if (!g_eng_init || !stereo_pcm || num_frames == 0) return -1;
    float *copy = (float *)malloc(num_frames * 2 * sizeof(float));
    if (!copy) return -2;
    memcpy(copy, stereo_pcm, num_frames * 2 * sizeof(float));

    pthread_mutex_lock(&g_eng.lock);
    int idx = -1;
    for (int i = 0; i < MAX_SLOTS; i++) {
        if (!g_eng.slots[i].active) {
            idx = i;
            break;
        }
    }
    /* If all slots full, steal oldest slot 0 */
    if (idx < 0) {
        idx = 0;
        free(g_eng.slots[0].pcm);
    }
    int id = g_eng.next_slot_id++;
    g_eng.slots[idx].active = 1;
    g_eng.slots[idx].id = id;
    g_eng.slots[idx].preview_only = preview_only ? 1 : 0;
    g_eng.slots[idx].pcm = copy;
    g_eng.slots[idx].num_frames = num_frames;
    g_eng.slots[idx].pos = 0;
    g_eng.slots[idx].volume = volume;
    pthread_mutex_unlock(&g_eng.lock);
    return id;
}

void eng_stop_all_sounds(void) {
    if (!g_eng_init) return;
    pthread_mutex_lock(&g_eng.lock);
    for (int i = 0; i < MAX_SLOTS; i++) {
        if (g_eng.slots[i].active) {
            free(g_eng.slots[i].pcm);
            g_eng.slots[i].pcm = NULL;
            g_eng.slots[i].active = 0;
        }
    }
    pthread_mutex_unlock(&g_eng.lock);
}

int eng_active_sound_count(void) {
    if (!g_eng_init) return 0;
    int cnt = 0;
    pthread_mutex_lock(&g_eng.lock);
    for (int i = 0; i < MAX_SLOTS; i++) {
        if (g_eng.slots[i].active) cnt++;
    }
    pthread_mutex_unlock(&g_eng.lock);
    return cnt;
}

void eng_get_levels(float *mic_lvl, float *sb_lvl, float *out_lvl) {
    if (!g_eng_init) return;
    if (mic_lvl) *mic_lvl = g_eng.mic_level;
    if (sb_lvl)  *sb_lvl  = g_eng.sb_level;
    if (out_lvl) *out_lvl = g_eng.out_level;
}

const char* eng_get_error(void) {
    if (!g_eng_init) return "";
    return g_eng.last_error;
}

int eng_rec_start(void) {
    if (!g_eng_init) return -1;
    const size_t max_samples = SAMPLE_RATE * 30; /* up to 30s */
    pthread_mutex_lock(&g_eng.rec_lock);
    if (!g_eng.rec_buf) {
        g_eng.rec_buf = (float *)malloc(max_samples * sizeof(float));
        if (!g_eng.rec_buf) {
            pthread_mutex_unlock(&g_eng.rec_lock);
            return -2;
        }
        g_eng.rec_cap = max_samples;
    }
    g_eng.rec_len = 0;
    g_eng.rec_active = 1;
    pthread_mutex_unlock(&g_eng.rec_lock);
    return 0;
}

int eng_rec_stop_wav(const char *wav_path) {
    if (!g_eng_init || !wav_path) return -1;
    pthread_mutex_lock(&g_eng.rec_lock);
    g_eng.rec_active = 0;
    size_t n = g_eng.rec_len;
    float *copy = NULL;
    if (n > 0 && g_eng.rec_buf) {
        copy = (float *)malloc(n * sizeof(float));
        if (copy) memcpy(copy, g_eng.rec_buf, n * sizeof(float));
    }
    g_eng.rec_len = 0;
    pthread_mutex_unlock(&g_eng.rec_lock);

    if (!copy || n == 0) {
        free(copy);
        return 0;
    }

    FILE *f = fopen(wav_path, "wb");
    if (!f) {
        free(copy);
        return -2;
    }

    uint32_t data_bytes = (uint32_t)(n * sizeof(int16_t));
    uint32_t riff_size = 36 + data_bytes;
    uint16_t audio_fmt = 1;
    uint16_t num_ch = 1;
    uint32_t sr = SAMPLE_RATE;
    uint32_t byte_rate = sr * num_ch * 2;
    uint16_t block_align = num_ch * 2;
    uint16_t bits = 16;
    uint32_t fmt_size = 16;

    fwrite("RIFF", 1, 4, f);
    fwrite(&riff_size, 4, 1, f);
    fwrite("WAVEfmt ", 1, 8, f);
    fwrite(&fmt_size, 4, 1, f);
    fwrite(&audio_fmt, 2, 1, f);
    fwrite(&num_ch, 2, 1, f);
    fwrite(&sr, 4, 1, f);
    fwrite(&byte_rate, 4, 1, f);
    fwrite(&block_align, 2, 1, f);
    fwrite(&bits, 2, 1, f);
    fwrite("data", 1, 4, f);
    fwrite(&data_bytes, 4, 1, f);

    int16_t chunk[1024];
    size_t pos = 0;
    while (pos < n) {
        size_t take = (n - pos < 1024) ? (n - pos) : 1024;
        for (size_t i = 0; i < take; i++) {
            float v = copy[pos + i];
            if (v > 1.0f) v = 1.0f;
            if (v < -1.0f) v = -1.0f;
            chunk[i] = (int16_t)(v * 32767.0f);
        }
        fwrite(chunk, sizeof(int16_t), take, f);
        pos += take;
    }

    fclose(f);
    free(copy);
    return (int)n;
}
