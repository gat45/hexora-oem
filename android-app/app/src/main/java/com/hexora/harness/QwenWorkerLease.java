package com.hexora.harness;

/** One engine load per worker PID. The owner calls claim under its generation lock. */
final class QwenWorkerLease {
    enum Decision { START, RUNNING, RECYCLE }
    private boolean claimed;

    synchronized Decision claim(boolean started, boolean poisoned) {
        if (poisoned) return Decision.RECYCLE;
        if (started) return Decision.RUNNING;
        if (claimed) return Decision.RECYCLE;
        claimed = true;
        return Decision.START;
    }

    static boolean ready(boolean started, boolean stopping, boolean poisoned,
                         int engineGeneration, int generation, String state) {
        return started && !stopping && !poisoned && engineGeneration >= 0
                && engineGeneration == generation && state.startsWith("prêt");
    }
}
