// Standalone counter-PCM source. No AudioOS Host, web service or Rust code.
// Use only the clocked plugin from a V7 test kit, never a live device.
#define _GNU_SOURCE
#include <stdint.h>
#include <inttypes.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <errno.h>
#include <unistd.h>
#include <sched.h>
#include <sys/resource.h>
#if __has_include(<alsa/asoundlib.h>)
#include <alsa/asoundlib.h>
#else
// Narrow Linux libasound.so.2 ABI for minimal runtime images without ALSA headers.
typedef struct _snd_pcm snd_pcm_t;
typedef struct _snd_pcm_hw_params snd_pcm_hw_params_t;
typedef struct _snd_pcm_sw_params snd_pcm_sw_params_t;
enum { SND_PCM_STREAM_PLAYBACK=0, SND_PCM_ACCESS_RW_INTERLEAVED=3 };
int snd_pcm_open(snd_pcm_t **,const char *,int,int);
int snd_pcm_format_value(const char *);
int snd_pcm_hw_params_malloc(snd_pcm_hw_params_t **);
int snd_pcm_hw_params_any(snd_pcm_t *,snd_pcm_hw_params_t *);
int snd_pcm_hw_params_set_access(snd_pcm_t *,snd_pcm_hw_params_t *,int);
int snd_pcm_hw_params_set_channels(snd_pcm_t *,snd_pcm_hw_params_t *,unsigned);
int snd_pcm_hw_params_set_rate_resample(snd_pcm_t *,snd_pcm_hw_params_t *,unsigned);
int snd_pcm_hw_params_set_rate(snd_pcm_t *,snd_pcm_hw_params_t *,unsigned,int);
int snd_pcm_hw_params_set_format(snd_pcm_t *,snd_pcm_hw_params_t *,int);
int snd_pcm_hw_params_set_period_size(snd_pcm_t *,snd_pcm_hw_params_t *,unsigned long,int);
int snd_pcm_hw_params_set_buffer_size(snd_pcm_t *,snd_pcm_hw_params_t *,unsigned long);
int snd_pcm_hw_params(snd_pcm_t *,snd_pcm_hw_params_t *);
void snd_pcm_hw_params_free(snd_pcm_hw_params_t *);
int snd_pcm_sw_params_malloc(snd_pcm_sw_params_t **);
int snd_pcm_sw_params_current(snd_pcm_t *,snd_pcm_sw_params_t *);
int snd_pcm_sw_params_set_start_threshold(snd_pcm_t *,snd_pcm_sw_params_t *,unsigned long);
int snd_pcm_sw_params(snd_pcm_t *,snd_pcm_sw_params_t *);
void snd_pcm_sw_params_free(snd_pcm_sw_params_t *);
long snd_pcm_writei(snd_pcm_t *,const void *,unsigned long);
int snd_pcm_drain(snd_pcm_t *);
int snd_pcm_close(snd_pcm_t *);
const char *snd_strerror(int);
#endif

#define OK(call) do {int e=(call); if(e<0){fprintf(stderr,#call " %s\n",snd_strerror(e)); exit(3);}}while(0)
static int64_t ns(clockid_t c) {
    struct timespec t;
    if (clock_gettime(c,&t)) abort();
    return t.tv_sec*1000000000LL+t.tv_nsec;
}
struct sample {int64_t begin,end,cpu; int cpu0,cpu1;};

int main(int argc, char **argv) {
    if(argc!=3 || !getenv("V7_METER") || !getenv("ALSA_CONFIG_PATH") || !getenv("ALSA_PLUGIN_DIR")) return 2;
    int seconds=atoi(argv[1]),ms=atoi(argv[2]);
    if(seconds<2 || seconds>120 || (ms!=80 && ms!=500)) return 2;
    const int hz=48000,step=hz/50;
    uint32_t *frames=malloc(hz*seconds*sizeof(uint32_t));
    struct sample *samples=calloc(seconds*50,sizeof(*samples));
    if(!frames || !samples) return 3;
    for (int i=0;i<hz*seconds;i++) frames[i]=64000000U+i; // V5 fixture 2
    snd_pcm_t *pcm;
    snd_pcm_hw_params_t *hw;
    OK(snd_pcm_open(&pcm,"hw:V5,0",SND_PCM_STREAM_PLAYBACK,0));
    OK(snd_pcm_hw_params_malloc(&hw));
    OK(snd_pcm_hw_params_any(pcm,hw));
    OK(snd_pcm_hw_params_set_access(pcm,hw,SND_PCM_ACCESS_RW_INTERLEAVED));
    OK(snd_pcm_hw_params_set_channels(pcm,hw,2));
    OK(snd_pcm_hw_params_set_rate_resample(pcm,hw,0));
    OK(snd_pcm_hw_params_set_rate(pcm,hw,hz,0));
    OK(snd_pcm_hw_params_set_format(pcm,hw,snd_pcm_format_value("S16_LE")));
    OK(snd_pcm_hw_params_set_period_size(pcm,hw,hz/100,0));
    OK(snd_pcm_hw_params_set_buffer_size(pcm,hw,hz*ms/1000));
    OK(snd_pcm_hw_params(pcm,hw));
    snd_pcm_hw_params_free(hw);
    if(ms==500) {
        snd_pcm_sw_params_t *sw;
        OK(snd_pcm_sw_params_malloc(&sw));
        OK(snd_pcm_sw_params_current(pcm,sw));
        OK(snd_pcm_sw_params_set_start_threshold(pcm,sw,hz*ms/1000));
        OK(snd_pcm_sw_params(pcm,sw));
        snd_pcm_sw_params_free(sw);
    }
    for (int i=0;i<seconds*50;i++) {
        struct sample *p=&samples[i];
        p->cpu0=sched_getcpu();
        int64_t base=ns(CLOCK_THREAD_CPUTIME_ID);
        p->begin=ns(CLOCK_MONOTONIC);
        long written=snd_pcm_writei(pcm,frames+i*step,step);
        p->end=ns(CLOCK_MONOTONIC);
        p->cpu=ns(CLOCK_THREAD_CPUTIME_ID)-base;
        p->cpu1=sched_getcpu();
        if (written!=step) {fprintf(stderr,"wrong transfer: %ld\n",written); return 4;}
    }
    OK(snd_pcm_drain(pcm));
    OK(snd_pcm_close(pcm));
    puts("frame,before_ns,after_ns,thread_ns,cpu0,cpu1");
    for (int i=0;i<seconds*50;i++) {
        struct sample *p=&samples[i];
        printf("%d,%"PRId64",%"PRId64",%"PRId64",%d,%d\n",i*step,p->begin,p->end,p->cpu,p->cpu0,p->cpu1);
    }
    return 0;
}
