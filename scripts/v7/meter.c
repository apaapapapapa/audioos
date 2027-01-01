// Test-only instrumentation around the V5 sink. One playback thread, one sink.
// The packaged Host, V5 clock, queue capacity and PCM verifier are unchanged.
#include "../v5/clock.c"
#include <sys/socket.h>

static int boundary(const struct sink *s, unsigned playing) {
    int fd = descriptor("V7_METER");
    // Timestamp in the worker. A slow observer must not inflate preload time.
    struct timespec cpu;
    if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &cpu)) return -EIO;
    uint64_t record[] = {s->seq, playing, now(), (uint64_t)cpu.tv_sec * NS + cpu.tv_nsec};
    char ack;
    if (fd < 0 || send(fd, record, sizeof(record), MSG_NOSIGNAL) != sizeof(record)
            || recv(fd, &ack, 1, 0) != 1 || ack != '+')
        return -EIO;
    return 0;
}

static int measured_drain(snd_pcm_ioplug_t *io) {
    struct sink *s = io->private_data;
    if (s->drained) return 0;
    int rc = drain(io);
    return rc ? rc : boundary(s, 0);
}

// Link this test module with --wrap. Never pause the worker between PCM blocks.
int __real_snd_pcm_ioplug_create(snd_pcm_ioplug_t *, const char *, snd_pcm_stream_t, int);
int __wrap_snd_pcm_ioplug_create(snd_pcm_ioplug_t *io, const char *name,
                                 snd_pcm_stream_t stream, int mode) {
    static snd_pcm_ioplug_callback_t measured;
    measured = callbacks;
    measured.drain = measured_drain;
    io->callback = &measured;
    if (boundary(io->private_data, 1)) return -EIO;
    return __real_snd_pcm_ioplug_create(io, name, stream, mode);
}
