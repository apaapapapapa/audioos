// A test-only ALSA output for the packaged Host. No physical device, mixer or resampler.
// Check exact counter PCM on admission and model a bounded device queue on CLOCK_MONOTONIC.
#define _GNU_SOURCE
#include <alsa/asoundlib.h>
#include <alsa/pcm_external.h>
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>

#define NS 1000000000ULL
#define BLOCK_HZ 50
#define MAX_SECONDS 120

struct sink {
    snd_pcm_ioplug_t io;
    uint32_t seq, key, rate, bits, seconds;
    int log_fd, times_fd;
    uint64_t submitted, start, previous, minimum, shortages, late_ns, stalled;
    unsigned samples;
    uint64_t service[MAX_SECONDS * BLOCK_HZ];
    int drained;
};

static uint64_t now(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) abort();
    return (uint64_t)ts.tv_sec * NS + ts.tv_nsec;
}

static int wait_until(uint64_t deadline) {
    struct timespec ts = { deadline / NS, deadline % NS };
    int err;
    do {
        err = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL);
    } while (err == EINTR);
    return -err;
}

static int noop(snd_pcm_ioplug_t *io) {
    (void)io;
    return 0;
}

// The ALSA staging area is empty after transfer. The separate clocked queue
// below applies backpressure before accepting any additional frames.
static snd_pcm_sframes_t pointer(snd_pcm_ioplug_t *io) {
    return io->appl_ptr % io->buffer_size;
}

static snd_pcm_sframes_t transfer(snd_pcm_ioplug_t *io, const snd_pcm_channel_area_t *areas,
                                  snd_pcm_uframes_t offset, snd_pcm_uframes_t count) {
    struct sink *s = io->private_data;
    uint64_t entry = now();
    unsigned width = s->bits / 4;
    // The separate boundary test sends partial blocks after the initial
    // prefill. Keep all V5–V7 builds on the exact 20 ms transfer contract.
    unsigned block = s->rate / BLOCK_HZ;
#ifdef AUDIOOS_TEST_GAPLESS
    int valid = count > 0 && count <= block && (s->start || count == block);
#else
    int valid = count == block;
#endif
    if (io->rate != s->rate || io->channels != 2 ||
        io->format != (s->bits == 16 ? SND_PCM_FORMAT_S16_LE : SND_PCM_FORMAT_S24_3LE) ||
        io->period_size != s->rate / 100 ||
        (io->buffer_size != 8 * io->period_size && io->buffer_size != 50 * io->period_size) || !valid ||
        s->samples >= MAX_SECONDS * BLOCK_HZ || s->submitted + count > (uint64_t)s->rate * s->seconds ||
        areas[0].first != 0 || areas[1].first != s->bits || areas[0].addr != areas[1].addr ||
        areas[0].step != width * 8 || areas[1].step != width * 8) {
        fprintf(stderr, "V5 unexpected ALSA format, period, block or length at track %u\n", s->seq);
        return -EINVAL;
    }
    // Time from the preceding return to this callback. The first block has
    // no predecessor. No device pacing or counter comparison in this sample.
    if (s->previous) s->service[s->samples++] = entry - s->previous;
    const uint8_t *p = (const uint8_t *)areas[0].addr + offset * width;
    for (unsigned i = 0; i < count; i++, p += width) {
        uint32_t expected = (uint64_t)s->key * 32000000U + s->submitted + i;
        if (p[0] != (uint8_t)expected || p[1] != (uint8_t)(expected >> 8) ||
            p[2] != (uint8_t)(expected >> 16) || p[3] != (uint8_t)(expected >> 24) ||
            (width == 6 && (p[4] != 0xa5 || p[5] != 0x5a))) {
            fprintf(stderr, "V5 PCM mismatch at track %u frame %" PRIu64 "\n", s->seq, s->submitted + i);
            return -EIO;
        }
    }

    uint64_t next = s->submitted + count;
    if (s->start) {
        // Do not admit more than the actual negotiated capacity, even during catch-up.
        uint64_t room = s->start + s->stalled + (next - io->buffer_size) * NS / s->rate;
        uint64_t ready = now();
        if (ready < room && wait_until(room)) return -EIO;
        uint64_t accepted = now();
        uint64_t exhausted = s->start + s->stalled + s->submitted * NS / s->rate;
        uint64_t remaining = exhausted > accepted ? exhausted - accepted : 0;
        if (remaining < s->minimum) s->minimum = remaining;
        if (accepted >= exhausted) {
            s->shortages++;
            fprintf(stderr,
                    "V5 underrun track=%u frame=%" PRIu64 " stage=%s late_ns=%" PRIu64 " service_ns=%" PRIu64
                    " compare_ns=%" PRIu64 " wait_ns=%" PRIu64 "\n",
                    s->seq, s->submitted,
                    entry >= exhausted ? "before-transfer" : (ready >= exhausted ? "compare" : "device-wait"),
                    accepted - exhausted, entry - s->previous, ready - entry, accepted - ready);
            // An empty device cannot play future frames during the stall.
            s->stalled += accepted - exhausted;
            if (accepted - exhausted > s->late_ns) s->late_ns = accepted - exhausted;
        }
    } else if (next == io->buffer_size) {
        // Pre-fill with verified frames. No zero padding or time compression.
        s->start = now();
    }
    s->submitted = next;
    s->previous = now();
    return count;
}

static int drain(snd_pcm_ioplug_t *io) {
    struct sink *s = io->private_data;
    if (s->drained) return 0;
    if (!s->start || s->submitted != (uint64_t)s->rate * s->seconds) return -EIO;
    if (wait_until(s->start + s->stalled + s->submitted * NS / s->rate)) return -EIO;
    uint64_t end = now();
    size_t bytes = sizeof(uint64_t) * s->samples;
    if (write(s->times_fd, s->service, bytes) != (ssize_t)bytes) return -EIO;
    if (dprintf(s->log_fd,
                "%u %u %u %u %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %u %u\n",
                s->seq, s->key, io->rate, s->bits, s->submitted, s->start, end, s->minimum, s->shortages,
                s->late_ns, s->samples, (unsigned)(io->buffer_size * 1000 / io->rate)) < 0)
        return -EIO;
    s->drained = 1;
    return 0;
}

static int release(snd_pcm_ioplug_t *io) {
    free(io->private_data);
    return 0;
}

static const snd_pcm_ioplug_callback_t callbacks = {
    .start = noop, .stop = noop, .pointer = pointer, .transfer = transfer, .drain = drain, .close = release
};

static int descriptor(const char *name) {
    const char *value = getenv(name);
    if (!value || !*value) return -1;
    char *end;
    long fd = strtol(value, &end, 10);
    return *end || fd < 3 || fd > INT32_MAX ? -1 : (int)fd;
}

SND_PCM_PLUGIN_DEFINE_FUNC(audioosv5) {
    (void)root;
    (void)conf;
    int plan = descriptor("V5_PLAN"), events = descriptor("V5_EVENTS");
    int times = descriptor("V5_TIMES");
    if (plan < 0 || events < 0 || times < 0 || stream != SND_PCM_STREAM_PLAYBACK) return -EINVAL;
    uint32_t row[5];
    if (read(plan, row, sizeof(row)) != sizeof(row)) return -EIO;
    struct sink *s = calloc(1, sizeof(*s));
    if (!s) return -ENOMEM;
    s->seq = row[0];
    s->key = row[1];
    s->rate = row[2];
    s->bits = row[3];
    s->seconds = row[4];
    if (s->key == 0 || s->key > 8 || !s->seconds || s->seconds > MAX_SECONDS ||
        !(((s->rate == 44100 || s->rate == 48000) && s->bits == 16) ||
          ((s->rate == 96000 || s->rate == 192000) && s->bits == 24))) {
        free(s);
        return -EINVAL;
    }
    s->minimum = UINT64_MAX;
    s->log_fd = events;
    s->times_fd = times;
    s->io.version = SND_PCM_IOPLUG_VERSION;
    s->io.name = "AudioOS clocked V5 sink";
    s->io.callback = &callbacks;
    s->io.private_data = s;
    s->io.poll_fd = -1;
    int err = snd_pcm_ioplug_create(&s->io, name, stream, mode);
    if (err < 0) {
        free(s);
        return err;
    }
    unsigned period = s->rate / 100 * (s->bits / 4);
    const unsigned exact[] = { [SND_PCM_IOPLUG_HW_ACCESS] = SND_PCM_ACCESS_RW_INTERLEAVED,
                               [SND_PCM_IOPLUG_HW_FORMAT] =
                                   s->bits == 16 ? SND_PCM_FORMAT_S16_LE : SND_PCM_FORMAT_S24_3LE,
                               [SND_PCM_IOPLUG_HW_CHANNELS] = 2,
                               [SND_PCM_IOPLUG_HW_RATE] = s->rate,
                               [SND_PCM_IOPLUG_HW_PERIOD_BYTES] = period };
    for (unsigned i = 0; i < sizeof(exact) / sizeof(exact[0]); i++) {
        err = snd_pcm_ioplug_set_param_list(&s->io, i, 1, &exact[i]);
        if (err < 0) {
            snd_pcm_ioplug_delete(&s->io);
            return err;
        }
    }
    // Expose both sizes for every run. Only the Host chooses between them.
    const unsigned periods[] = { 8, 50 };
    const unsigned sizes[] = { period * 8, period * 50 };
    err = snd_pcm_ioplug_set_param_list(&s->io, SND_PCM_IOPLUG_HW_PERIODS, 2, periods);
    if (err >= 0) err = snd_pcm_ioplug_set_param_list(&s->io, SND_PCM_IOPLUG_HW_BUFFER_BYTES, 2, sizes);
    if (err < 0) {
        snd_pcm_ioplug_delete(&s->io);
        return err;
    }
    *pcmp = s->io.pcm;
    return 0;
}
SND_PCM_PLUGIN_SYMBOL(audioosv5)
