// Mirror the archived test-mmio write loop but keep the idle device's EN at 0.
#include <stdint.h>
#include <stdio.h>
#include <fcntl.h>
#include <time.h>
#include <sys/mman.h>
#include <unistd.h>
#include <assert.h>
static uint64_t ns(void) {
    struct timespec ts;
    assert(clock_gettime(CLOCK_MONOTONIC,&ts)==0);
    return ts.tv_sec*1000000000ULL+ts.tv_nsec;
}
int main(void){
    int fd=open("/dev/mem",O_RDWR|O_SYNC);
    assert(fd>=0);
    volatile uint32_t *en=mmap(NULL,4096,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0x81000000);
    assert(en!=MAP_FAILED && *en==0);
    const unsigned count=10000000;
    for(int trial=0;trial<3;trial++){
        uint64_t start=ns();
        for(unsigned i=0;i<count;i++) *en=0;
        __asm__ volatile("dsb sy" ::: "memory");
        uint64_t elapsed=ns()-start;
        assert(*en==0);
        printf("%.6f\n",(double)elapsed/count);
    }
}
