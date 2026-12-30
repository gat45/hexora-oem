package com.hexora.harness;

import static com.hexora.harness.QwenWorkerLease.Decision.*;
import java.util.concurrent.atomic.AtomicInteger;

public class QwenWorkerLeaseTest {
    public static void main(String[] args) throws Exception {
        QwenWorkerLease lease = new QwenWorkerLease();
        assert lease.claim(false, false) == START;
        assert lease.claim(true, false) == RUNNING;
        assert lease.claim(true, true) == RECYCLE;
        assert lease.claim(false, false) == RECYCLE;
        assert new QwenWorkerLease().claim(false, true) == RECYCLE;
        QwenWorkerLease cold = new QwenWorkerLease();
        assert cold.claim(false,false) == START;
        assert cold.claim(false,false) == RECYCLE;
        for(int mask=0;mask<32;mask++) {
            boolean ok=QwenWorkerLease.ready((mask&1)!=0,(mask&2)!=0,(mask&4)!=0,
                    (mask&8)!=0 ? 2 : 1,2,(mask&16)!=0 ? "prêt (port 8080)" : "chargement");
            assert ok==(mask==25);
        }
        AtomicInteger n = new AtomicInteger();
        QwenWorkerLease fresh = new QwenWorkerLease();
        Thread[] threads = new Thread[32];
        for(int i=0;i<threads.length;i++) {
            threads[i]=new Thread(()->{ if(fresh.claim(false,false)==START)n.incrementAndGet(); });
            threads[i].start();
        }
        for(Thread t:threads)t.join();
        assert n.get()==1;
        System.out.println("PASS worker lease, 32 readiness cases and 32 contenders");
    }
}
