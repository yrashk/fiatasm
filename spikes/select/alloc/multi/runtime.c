// Deterministic 64 KiB payload, preflight round trips and CPU time per call.
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "lz4.h"
#include "xxhash.h"
#include "zlib.h"

enum { N=65536 };
static unsigned char input[N], output[N], packed[2*N];
static uint64_t now(void) {
    struct timespec t;
    if(clock_gettime(CLOCK_PROCESS_CPUTIME_ID,&t)) abort();
    return (uint64_t)t.tv_sec*1000000000 + t.tv_nsec;
}
static uint64_t once(int kind, unsigned i) {
    if(kind==0) return XXH64(input,N,i);
    int n;
    if(kind==1) {
        n=LZ4_compress_default((char*)input,(char*)packed,N,sizeof packed);
        if(!n || LZ4_decompress_safe((char*)packed,(char*)output,n,N)!=N) abort();
    } else {
        uLongf size=sizeof packed, decoded=N;
        if(compress2(packed,&size,input,N,1)!=Z_OK ||
           uncompress(output,&decoded,packed,size)!=Z_OK || decoded!=N) abort();
        n=(int)size;
    }
    return (uint64_t)n*65537+output[i%N];
}
int main(int argc,char **argv) {
    int scale=argc==2 ? atoi(argv[1]) : 1;
    if(scale<1 || scale>100) return 1;
    uint32_t r=1;
    for(int j=0;j<N;j++) {
        r=r*1664525u+1013904223u;
        input[j]=j%128<32 ? r>>24 : (unsigned)j%251;
    }
    for(int k=0;k<3;k++) {
        int n=scale*(k==0?1000:k==1?160:10);
        uint64_t digest=0;
        memset(output,0,N);
        once(k,0);
        if(k && memcmp(input,output,N)) abort();
        uint64_t start=now();
        for(int i=0;i<n;i++) digest=digest*31+once(k,i);
        uint64_t elapsed=now()-start;
        if(k && memcmp(input,output,N)) abort();
        printf("%s %llu %llu\n",k==0?"xxh64":k==1?"lz4":"zlib",
               (unsigned long long)(elapsed/n),(unsigned long long)digest);
    }
}
