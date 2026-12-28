#include <suitesparse/cholmod.h>
#include <string.h>
static cholmod_common c;
static cholmod_factor *L;
int factor(int n,int nnz,int *p,int *i,double *x){
 cholmod_start(&c);
 cholmod_sparse a={0};
 a.nrow=a.ncol=n;a.nzmax=nnz;a.p=p;a.i=i;a.x=x;a.stype=-1;
 a.itype=CHOLMOD_INT;a.xtype=CHOLMOD_REAL;a.dtype=CHOLMOD_DOUBLE;a.sorted=a.packed=1;
 L=cholmod_analyze(&a,&c);
 if(!L||!cholmod_factorize(&a,L,&c)||L->minor!=n) return 1;
 return 0;
}
int solve(double *b,double *x){
 cholmod_dense v={0};v.nrow=v.d=v.nzmax=L->n;v.ncol=1;v.x=b;v.xtype=CHOLMOD_REAL;v.dtype=CHOLMOD_DOUBLE;
 cholmod_dense *y=cholmod_solve(CHOLMOD_A,L,&v,&c);
 if(!y)return 1;
 memcpy(x,y->x,L->n*sizeof(double));cholmod_free_dense(&y,&c);return 0;
}
void cleanup(void){cholmod_free_factor(&L,&c);cholmod_finish(&c);}
