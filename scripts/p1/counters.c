// Open counting events only for the child playback thread, never system-wide.
// Let Linux supply the target architecture's perf ABI and syscall number.
#define _GNU_SOURCE
#include <errno.h>
#include <linux/perf_event.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <unistd.h>

int open_counter(int tid, unsigned type, uint64_t config) {
    if (tid <= 0) {
        errno = EINVAL;
        return -1;
    }
    struct perf_event_attr attr = {
        .size = sizeof(struct perf_event_attr),
        .type = type,
        .config = config,
        .exclude_kernel = 1,
        .exclude_hv = 1,
        .read_format = PERF_FORMAT_TOTAL_TIME_ENABLED | PERF_FORMAT_TOTAL_TIME_RUNNING,
    };
    return (int)syscall(SYS_perf_event_open, &attr, tid, -1, -1, PERF_FLAG_FD_CLOEXEC);
}
