/*
 * Radix-2 iterative Cooley-Tukey FFT in C: the same algorithm as
 * src/fourier/fft.py (bit-reverse, then log2(n) stages of butterflies),
 * on split real/imaginary double arrays.
 *
 * Built into a shared library by src/fourier/c_fft.py and called via ctypes.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#define EXPORT __declspec(dllexport)
#else
#include <time.h>
#define EXPORT __attribute__((visibility("default")))
#endif

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static int is_power_of_two(int n) { return n > 0 && (n & (n - 1)) == 0; }

static void bit_reverse_permute(double *re, double *im, int n) {
    /* j walks the bit-reversed counter: adding 1 at the top bit and carrying downwards. */
    int j = 0;
    for (int i = 1; i < n; i++) {
        int bit = n >> 1;
        while (j & bit) {
            j ^= bit;
            bit >>= 1;
        }
        j |= bit;
        if (i < j) {
            double t = re[i]; re[i] = re[j]; re[j] = t;
            t = im[i]; im[i] = im[j]; im[j] = t;
        }
    }
}

static void butterflies(double *re, double *im, int n, const double *wr, const double *wi) {
    for (int length = 2; length <= n; length <<= 1) {
        int half = length >> 1;
        int stride = n / length;
        for (int start = 0; start < n; start += length) {
            for (int k = 0; k < half; k++) {
                int top = start + k;
                int bot = top + half;
                double c = wr[k * stride];
                double s = wi[k * stride];
                double tr = re[bot] * c - im[bot] * s;
                double ti = re[bot] * s + im[bot] * c;
                re[bot] = re[top] - tr;
                im[bot] = im[top] - ti;
                re[top] += tr;
                im[top] += ti;
            }
        }
    }
}

/* In-place FFT. Returns 0 on success, -1 if n is not a power of two, -2 on allocation failure. */
EXPORT int fft_radix2(double *re, double *im, int n, int inverse) {
    if (!is_power_of_two(n)) return -1;
    if (n == 1) return 0;

    int half = n / 2;
    double *wr = malloc(sizeof(double) * half);
    double *wi = malloc(sizeof(double) * half);
    if (!wr || !wi) {
        free(wr);
        free(wi);
        return -2;
    }
    double sign = inverse ? 1.0 : -1.0;
    for (int k = 0; k < half; k++) {
        double angle = sign * 2.0 * M_PI * k / n;
        wr[k] = cos(angle);
        wi[k] = sin(angle);
    }

    bit_reverse_permute(re, im, n);
    butterflies(re, im, n, wr, wi);

    if (inverse) {
        double scale = 1.0 / n;
        for (int i = 0; i < n; i++) {
            re[i] *= scale;
            im[i] *= scale;
        }
    }
    free(wr);
    free(wi);
    return 0;
}

static double now_seconds(void) {
#ifdef _WIN32
    LARGE_INTEGER freq, count;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&count);
    return (double)count.QuadPart / (double)freq.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
#endif
}

/*
 * Time `reps` forward FFTs of the given input entirely inside C, so the result
 * excludes Python/ctypes call overhead. Each rep restores the input first
 * (a memcpy, negligible next to the FFT). Returns seconds per FFT, or a
 * negative value on error.
 */
EXPORT double fft_bench(const double *re_in, const double *im_in, int n, int reps) {
    if (!is_power_of_two(n) || reps < 1) return -1.0;
    double *re = malloc(sizeof(double) * n);
    double *im = malloc(sizeof(double) * n);
    if (!re || !im) {
        free(re);
        free(im);
        return -2.0;
    }
    double start = now_seconds();
    for (int r = 0; r < reps; r++) {
        memcpy(re, re_in, sizeof(double) * n);
        memcpy(im, im_in, sizeof(double) * n);
        fft_radix2(re, im, n, 0);
    }
    double elapsed = now_seconds() - start;
    free(re);
    free(im);
    return elapsed / reps;
}
