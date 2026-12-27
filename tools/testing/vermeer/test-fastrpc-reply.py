#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check actual FastRPC send/reply reference ownership without using a DSP."""
from pathlib import Path
import argparse
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[3]


def function(source, name):
    match = re.search(r'(?m)^[\w *]+\b' + re.escape(name) +
                      r'\([^;{}]*\)\n\{', source)
    if not match:
        raise ValueError(name)
    start = match.start()
    opening = source.index('{', start)
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


HARNESS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <errno.h>
#include <pthread.h>
typedef uint32_t u32;
#define GENMASK(h,l) ((~0UL >> (63-(h))) & (~0UL << (l)))
#define GENMASK_ULL(h,l) ((~0ULL >> (63-(h))) & (~0ULL << (l)))
#define FIELD_GET(mask,value) (((mask) & (value)) >> __builtin_ctzll(mask))
#define WRITE_ONCE(x,v) ((x)=(v))
#define READ_ONCE(x) (x)
#define dma_rmb() ((void)0)
#define FASTRPC_POLL_MAX_TIMEOUT_US 100
#define read_poll_timeout_atomic(op,val,cond,delay,timeout,first,ctx) \
 ((val)=op(ctx), (cond) ? 0 : -ETIMEDOUT)
#define dev_warn_ratelimited(...) ((void)0)
#define fastrpc_workqueue NULL
#define PAGE_SIZE 4096
#define roundup(x,y) (((x)+(y)-1)&~((y)-1))
#define dev_err(...) ((void)0)
#define mutex_lock(l) assert(!pthread_mutex_lock(l))
#define mutex_unlock(l) assert(!pthread_mutex_unlock(l))
#define spin_lock_irqsave(l,f) do { (f)=0; assert(!pthread_mutex_lock(l)); } while(0)
#define spin_unlock_irqrestore(l,f) do { (void)(f); assert(!pthread_mutex_unlock(l)); } while(0)
struct fastrpc_invoke_ctx;
struct work_struct { struct fastrpc_invoke_ctx *ctx; };
struct completion { unsigned count; struct fastrpc_invoke_ctx *ctx; };
struct device { void *data; };
struct rpmsg_device { struct device dev; void *ept; };
struct fastrpc_channel_ctx {
 pthread_mutex_t lock,send_lock; struct fastrpc_invoke_ctx *ctx_idr; struct rpmsg_device *rpdev;
 bool sent_rpc;
};
struct fastrpc_user { struct fastrpc_channel_ctx *cctx; u32 client_id,pd; };
struct fastrpc_session_ctx { int unused; };
struct fastrpc_msg { u32 client_id,tid,handle,sc; uint64_t ctx,addr,size; };
struct fastrpc_invoke_rsp { uint64_t ctx; int retval; };
struct fastrpc_invoke_ctx {
 struct fastrpc_user *fl; struct fastrpc_channel_ctx *cctx;
 struct fastrpc_msg msg; uint64_t ctxid,msg_sz;
 struct { uint64_t dma_addr; } *buf;
 u32 sc; u32 *poll_addr; int retval; bool reply_pending,is_work_done; unsigned refs;
 struct completion work; struct work_struct put_work;
};
static struct { unsigned pid; } task={123}, *current=&task;
static unsigned completed,scheduled,freed;
static bool drop_caller_on_complete,reply_in_send;
static int send_error;
static struct rpmsg_device rpdev;
static struct fastrpc_channel_ctx channel;
static struct fastrpc_user user;
static struct fastrpc_invoke_rsp response={.ctx=0x10101,.retval=42};
static void *dev_get_drvdata(struct device *d) {return d->data;}
static struct fastrpc_invoke_ctx *idr_find(struct fastrpc_invoke_ctx **p,unsigned long id) {
 assert(id==1);return *p;
}
static void fastrpc_context_get(struct fastrpc_invoke_ctx *ctx) {assert(ctx->refs);ctx->refs++;}
static void fastrpc_context_put(struct fastrpc_invoke_ctx *ctx) {
 assert(ctx->refs);
 if(!--ctx->refs) {assert(channel.ctx_idr==ctx);channel.ctx_idr=NULL;freed++;free(ctx);}
}
static void complete(struct completion *c) {
 completed++;c->count++;
 if(drop_caller_on_complete) {drop_caller_on_complete=false;fastrpc_context_put(c->ctx);}
}
/* Run the release worker immediately: a duplicate must not release it again. */
static void queue_work(void *queue,struct work_struct *w) {
 (void)queue;scheduled++;fastrpc_context_put(w->ctx);
}
static int fastrpc_rpmsg_callback(struct rpmsg_device *,void *,int,void *,u32);
static int rpmsg_send(void *ept,void *data,size_t len) {
 assert(ept==&rpdev && len==sizeof(struct fastrpc_msg));
 assert(pthread_mutex_trylock(&channel.send_lock)==EBUSY);
 struct fastrpc_msg *msg=data;assert(msg->ctx==response.ctx);
 if(reply_in_send) assert(!fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0));
 return send_error;
}
'''

MAIN = r'''
static struct fastrpc_invoke_ctx *new_context(void) {
 struct fastrpc_invoke_ctx *ctx=calloc(1,sizeof(*ctx));assert(ctx);
 ctx->fl=&user;ctx->cctx=&channel;ctx->ctxid=0x10100;ctx->refs=1;
 ctx->work.ctx=ctx;ctx->put_work.ctx=ctx;channel.ctx_idr=ctx;
 return ctx;
}
static void *reply_thread(void *p) {
 (void)p;int r=fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0);
 assert(!r || r==-ENOENT);return NULL;
}
int main(void) {
 assert(!pthread_mutex_init(&channel.lock,NULL));
 assert(!pthread_mutex_init(&channel.send_lock,NULL));
 rpdev.dev.data=&channel;rpdev.ept=&rpdev;channel.rpdev=&rpdev;
 user.cctx=&channel;user.pd=1;
 assert(fastrpc_rpmsg_callback(&rpdev,&response,0,NULL,0)==-EINVAL);
 assert(fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0)==-ENOENT);
 struct fastrpc_invoke_ctx *ctx=new_context();
 /* IDR publication precedes the send: no send reference exists yet. */
 assert(fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0)==-ENOENT);
 assert(ctx->refs==1 && !completed && !scheduled);
 assert(!fastrpc_invoke_send(NULL,ctx,0,10) && ctx->refs==2);
 struct fastrpc_invoke_rsp stale={.ctx=0x20101,.retval=-EIO};
 struct fastrpc_invoke_rsp notification={.ctx=FASTRPC_DSP_PD_NOTIFY_CTX};
 assert(!fastrpc_rpmsg_callback(&rpdev,&stale,sizeof(stale),NULL,0));
 assert(!fastrpc_rpmsg_callback(&rpdev,&notification,sizeof(notification),NULL,0));
 assert(ctx->reply_pending && ctx->refs==2 && !completed && !scheduled);
 assert(!fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0));
 assert(ctx->refs==1 && completed==1 && scheduled==1 && ctx->retval==42);
 assert(fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0)==-ENOENT);
 assert(ctx->refs==1 && completed==1 && scheduled==1);
 fastrpc_context_put(ctx);
 /* A send failure drops its reference; a late reply cannot drop the caller's. */
 ctx=new_context();send_error=-EIO;
 assert(fastrpc_invoke_send(NULL,ctx,0,10)==-EIO && ctx->refs==1);
 assert(fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0)==-ENOENT);
 fastrpc_context_put(ctx);
 /* An already delivered reply owns the send reference, even on send error. */
 ctx=new_context();reply_in_send=true;
 assert(fastrpc_invoke_send(NULL,ctx,0,10)==-EIO && ctx->refs==1);
 fastrpc_context_put(ctx);reply_in_send=false;send_error=0;
 /* The awakened caller can release its reference before the worker is queued. */
 ctx=new_context();assert(!fastrpc_invoke_send(NULL,ctx,0,10));
 drop_caller_on_complete=true;
 assert(!fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0));
 assert(!channel.ctx_idr);
 assert(fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0)==-ENOENT);
 /* Parallel duplicate replies may consume only one send reference. */
 ctx=new_context();assert(!fastrpc_invoke_send(NULL,ctx,0,10));
 unsigned before=scheduled;pthread_t threads[16];
 for(unsigned i=0;i<16;i++) assert(!pthread_create(&threads[i],NULL,reply_thread,NULL));
 for(unsigned i=0;i<16;i++) assert(!pthread_join(threads[i],NULL));
 assert(scheduled==before+1 && ctx->refs==1);
 fastrpc_context_put(ctx);assert(freed==5 && !channel.ctx_idr);
 /* Channel removal after internal_invoke's initial check, before the send. */
 ctx=new_context();channel.rpdev=NULL;
 assert(fastrpc_invoke_send(NULL,ctx,0,10)==-EPIPE);
 assert(ctx->refs==1 && !ctx->reply_pending);
 fastrpc_context_put(ctx);assert(freed==6);
 /* Polling without an rpmsg response must also release the send reference. */
 channel.rpdev=&rpdev;ctx=new_context();
 u32 poll_word=0;ctx->poll_addr=&poll_word;
 assert(!fastrpc_invoke_send(NULL,ctx,0,10) && ctx->refs==2);
 assert(poll_for_remote_response(ctx)==-EIO && ctx->refs==2);
 poll_word=FASTRPC_POLL_RESPONSE;
 assert(!poll_for_remote_response(ctx));
 assert(ctx->refs==1 && ctx->is_work_done && ctx->retval==0);
 assert(fastrpc_rpmsg_callback(&rpdev,&response,sizeof(response),NULL,0)==-ENOENT);
 fastrpc_context_put(ctx);assert(freed==7);
 pthread_mutex_destroy(&channel.send_lock);
 pthread_mutex_destroy(&channel.lock);
 puts("PASS: unsent, duplicate, parallel and late replies; send failure/reply race; caller release before worker; endpoint removed before send; poll-only completion; exactly one release per send");
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', nargs='?', type=Path,
                        default=ROOT / 'drivers/misc/fastrpc.c')
    args = parser.parse_args()
    source = args.source.read_text()
    names = ("FASTRPC_CTXID_MASK", "FASTRPC_CTXID_SEQ_MASK",
             "FASTRPC_DSP_PD_NOTIFY_CTX", "FASTRPC_POLL_RESPONSE")
    defines = "\n".join(re.search(r"(?m)^#define " + name + r"\s+[^\n]+", source)[0]
                        for name in names)
    code = defines + "\n" + HARNESS + function(source, 'fastrpc_invoke_send') + '\n'
    code += function(source, 'fastrpc_read_poll_addr') + '\n'
    code += function(source, 'poll_for_remote_response') + '\n'
    code += function(source, 'fastrpc_rpmsg_callback') + MAIN
    with tempfile.TemporaryDirectory(prefix='vermeer-fastrpc-reply-') as tmp:
        cfile, binary = Path(tmp) / 'reply.c', Path(tmp) / 'reply'
        cfile.write_text(code)
        subprocess.run(['cc', '-std=gnu11', '-g', '-O1', '-Wall', '-Wextra',
                        '-Wno-unused-parameter', '-Wno-sign-compare',
                        '-fsanitize=address,undefined',
                        '-fno-omit-frame-pointer', '-pthread', str(cfile),
                        '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    main()
