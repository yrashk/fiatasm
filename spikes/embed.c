/* S5: same Lira source as a library. No syscalls in the blob; "files" live in memory. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include "../include/fiat.h"
static const char *text = "let x = 0x10 ; hi\nemit 1, \"abc\", x >> 2\n"; static long at;
static int64_t rd(int64_t h, void *b, int64_t n){ long l=strlen(text)-at; if(n>7)n=7; if(n>l)n=l; memcpy(b,text+at,n); at+=n; return n; }
static int64_t wr(int64_t h,const void*b,int64_t n){return n;}
static int64_t op(const char*p,int64_t f){ return strcmp(p,"mem:a")?-1:7; }
static int64_t cl(int64_t h){return 0;}
static int64_t ex(int64_t c){exit(99);}
static const char*ar(int64_t i){return i==1?"mem:a":0;}
int main(int c,char**v){
  FILE*f=fopen(v[1],"rb"); char*m=mmap(0,65536,7,MAP_PRIVATE|MAP_ANON,-1,0); fread(m,1,65536,f); __builtin___clear_cache(m,m+65536);
  fiat_dev*d=aligned_alloc(4096,(4<<20)+8192); memset(d,0,(4<<20)+8192); d->read=rd;d->write=wr;d->open=op;d->close=cl;d->exit=ex;d->arg=ar;
  long n=((long(*)(void*))m)(d); printf("%016lx %ld tokens, via memory devices\n",((unsigned long*)d)[16],n); return !(n==12);
}
