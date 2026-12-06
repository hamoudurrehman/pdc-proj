#include <stdio.h>
#include <stdlib.h>
#include <omp.h>
#define N (1L<<25)
int main(){ double *a=malloc(N*8),*b=malloc(N*8),*c=malloc(N*8);
#pragma omp parallel for
 for(long i=0;i<N;i++){a[i]=1;b[i]=2;c[i]=0;}
 double best=1e9;
 for(int r=0;r<10;r++){ double t=omp_get_wtime();
#pragma omp parallel for
  for(long i=0;i<N;i++) c[i]=a[i]+3.0*b[i];
  t=omp_get_wtime()-t; if(t<best)best=t; }
 printf("threads %d triad %.1f GB/s (check %.0f)\n", omp_get_max_threads(), 3.0*N*8/best/1e9, c[N/2]);
 return 0; }
