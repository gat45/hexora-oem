package com.hexora.harness;

import java.io.*;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import java.net.ServerSocket;

/**
 * Utilitaires d'E/S bornés pour le pont natif :
 * - BridgeIO.run : exécute un processus, plafonne la sortie conservée (256 Kio), tue l'enfant
 *   et attend la fin du lecteur en cas de timeout/interruption (pas de processus ni thread orphelin) ;
 * - BridgeIO.readExact : lit exactement N octets ou renvoie une erreur protocole (400/413) ;
 * - BridgeIO.Listener : publication de socket synchronisée avec l'arrêt du service.
 */
final class BridgeIO {
    static final int LIMIT = 256 * 1024;

    private BridgeIO() {}

    static String run(ProcessBuilder builder, long timeoutMs) throws Exception {
        Process process = builder.redirectErrorStream(true).start();
        ByteArrayOutputStream kept = new ByteArrayOutputStream();
        AtomicReference<IOException> failure = new AtomicReference<>();
        long[] total = {0};
        Thread reader = new Thread(() -> {
            try (InputStream input = process.getInputStream()) {
                byte[] chunk = new byte[8192];
                int n;
                while ((n = input.read(chunk)) != -1) {
                    int take = Math.min(n, LIMIT - kept.size());
                    if (take > 0) kept.write(chunk, 0, take);
                    total[0] += n;
                }
            } catch (IOException e) {
                failure.set(e);
            }
        }, "hexora-output");
        reader.setDaemon(true);
        try {
            process.getOutputStream().close();
            reader.start();
            if (!process.waitFor(timeoutMs, TimeUnit.MILLISECONDS))
                throw new IOException("timeout " + timeoutMs + " ms");
            reader.join(500);
            if (reader.isAlive()) throw new IOException("sortie incomplète");
            if (failure.get() != null) throw failure.get();
            String text = kept.toString("UTF-8").trim();
            if (total[0] > LIMIT) text += "\n[sortie tronquée à " + LIMIT + " octets]";
            return process.exitValue() == 0 ? text : "Erreur code " + process.exitValue() + " : " + text;
        } finally {
            if (process.isAlive()) process.destroyForcibly();
            close(process.getInputStream());
            close(process.getErrorStream());
            close(process.getOutputStream());
            if (reader.isAlive()) {
                reader.interrupt();
                try {
                    reader.join(1000);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                }
                if (reader.isAlive()) reader.interrupt();
            }
        }
    }

    private static void close(Closeable c) {
        try { c.close(); } catch (IOException ignored) {}
    }

    static byte[] readExact(InputStream input, int size) throws IOException {
        if (size < 0 || size > 1_000_000) throw new ProtocolError(413);
        byte[] bytes = new byte[size];
        try {
            new DataInputStream(input).readFully(bytes);
        } catch (EOFException e) {
            throw new ProtocolError(400);
        }
        return bytes;
    }

    static final class ProtocolError extends IOException {
        final int status;

        ProtocolError(int status) {
            this.status = status;
        }
    }

    static final class Listener implements Closeable {
        private ServerSocket socket;
        private boolean stopped;

        synchronized boolean register(ServerSocket value) {
            if (stopped || socket != null) {
                BridgeIO.close(value);
                return false;
            }
            socket = value;
            return true;
        }

        public synchronized void close() {
            stopped = true;
            if (socket != null) BridgeIO.close(socket);
            socket = null;
        }
    }
}
