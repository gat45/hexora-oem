# 66 - Panne de démarrage du moteur Qwen4 et comparaison avec l'app officielle

Date : 2026-12-30. Appareil : OnePlus 15 (CPH2747), Hexagon v81. App : `com.hexora.harness`.

## 1. Résumé
- **Panne :** au démarrage, le moteur mourait par intermittence avec `MoE expert id is out of range`. L'app semblait bloquée, car le client HTTP attendait encore 30 s.
- **Cause :** une boucle du code DSP, vectorisée par clang 19, salit une ligne de cache qui appartient à un autre tenseur. Le vidage de fin de lot remet alors d'anciennes valeurs sur les numéros d'experts de la couche 0.
- **Correctif :** une directive de compilation sur cette boucle, commit `57700555`.
- **Validation :** 30 démarrages naturels réussis sur 30 avec le correctif, 8 sur 15 sans.
- **État :** l'app corrigée est **installée depuis le 30/12 à 16:03**. Contrôle : **12 démarrages réussis sur 12**, du premier coup.
- **Débits :** l'app officielle 0.5.15 est plus rapide qu'Hexora de 2 à 33 % selon le test, avec le même modèle Q4_0 (réserves en section 6).

## 2. Cause

### 2.1 Observé sur le téléphone
1. Le processus `com.hexora.harness:qwen` meurt en moins de 0,5 s. Ce n'est pas un blocage.
2. Juste avant le vidage de cache de fin de lot, la mémoire contient les bons identifiants d'experts en `eaf86200` (`8, 0x77, 0x64, 0x80`). Juste après, elle contient d'anciens logits (`c0590000 c01c2000 c00e2000 c007e000`).
3. Cette ligne est propre après l'opération 23 du premier lot. Après l'opération 24, elle est modifiée en cache et absente de la table de suivi `dirty_ranges` (un essai pour chaque point).
4. L'opération 24 calcule l'expert partagé et sa porte sigmoïde. Sa seconde sortie, 24 flottants, est en `eaf86180`. Le vecteur suivant de 128 octets commence en `eaf86200`.

### 2.2 Vu dans le code compilé
La boucle finale de `hvx_mm_sigmoid_1row_f32` recopie ces 24 valeurs :

```c
for (uint32_t j = 0; j < cnt; ++j) {
    dst[(size_t) (r0 + j) * dst_stride_elms] = dots[j];
}
```

clang 19 la transforme en écritures masquées, dont deux visent le vecteur suivant :

```
175f0:  if (q1) vmem(r7+#0x1) = v3
17630:  if (q3) vmem(r5+#0x1) = v7
```

Le masque empêche de changer les données, mais la ligne de cache est tout de même marquée modifiée. Ce dernier point est déduit du comportement observé. L'essai de la section 4 le confirme indirectement : sans ces écritures, la panne disparaît.

### 2.3 Pourquoi l'app officielle n'est pas touchée
La fonction source est identique dans MobiInfer 0.5.15. Sa bibliothèque publiée est compilée avec clang 21, et ces écritures n'y figurent pas. La même source compilée ici avec clang 19 contient le défaut.

### 2.4 Le commit officiel fcd38824 (#605) ne suffit pas
Il agrandit la table de suivi et vide le cache avant certaines opérations. Le lot fautif ne compte que 26 opérations, donc la table ne déborde pas. Essai séparé, non concluant statistiquement : 5 démarrages réussis sur 6 avec, 4 sur 7 sans.

## 3. Correctif
Fichier `ggml/src/ggml-hexagon/htp/matmul-ops.c`, juste avant la boucle ci-dessus :

```c
#pragma clang loop vectorize(disable)
```

| Dépôt | Branche | Commit |
|---|---|---|
| `gat45/Mobiinfer-Fix` (privé) | `fix/hexagon-demarrage-topk` | `57700555` |
| `gat45/Mobiinfer-Fix` (privé), base 0.5.15 | `hexora/base-0515-20261230` | `72f411a9` |

Après correction, la fonction compilée ne contient plus d'écriture masquée vers `dst`. Celle qui reste concerne un tampon sur la pile. D'autres fonctions ont des boucles vectorisées du même genre ; celles que j'ai relues écrivent dans des tampons de travail. L'ensemble n'a pas été audité.

## 4. Validation sur le téléphone
Série du 30/12, de 13:21 à 13:36. Les deux bibliothèques sont compilées de la même façon et ne diffèrent que par le correctif. Les bras sont alternés, avec arrêt complet de l'app avant chaque démarrage.

| Démarrages réussis | Avec correctif | Témoin |
|---|---|---|
| Naturels | **30/30** | 8/15 |
| `LLAMA_MOE_CHUNK_BUDGET_CHUNKS` forcé de 116 à 122 | **15/15** | 0/5 |

- Test exact de Fisher unilatéral sur les démarrages naturels : p = 0,00014.
- Les 7 échecs naturels du témoin portent tous le message `MoE expert id is out of range`.
- Le chargement de la bonne bibliothèque est confirmé dans le journal des 66 démarrages.
- Un essai témoin à budget 120 a été écarté puis refait : le script avait pris une réponse vide de `pidof` pour une mort du processus. Le second essai a échoué avec le message attendu.
- Conséquence : le chiffre antérieur de « 15 échecs sur 15 » pouvait contenir jusqu'à 3 essais douteux.
- Réglages : `debug.mobiinfer.draft_p_min=0.90`, `cache_slots` vide. **Non testés : `p_min` 0,30 et cache 96.**

Relevé complet : `artifacts/demarrage_qwen_essais_20261230.txt`.

## 5. App corrigée
- Base : l'APK installé, construit le 30/12 à 13:57 (empreinte en section 8).
- Seule différence de contenu : `lib/arm64-v8a/libggml-htp-v81.so`.
- Même certificat de signature, donc mise à jour possible sans effacer les données.
- **Installation faite le 30/12 à 16:03**, par-dessus l'app précédente. Seule `libggml-htp-v81.so` diffère entre les deux APK ; signature identique, modèles intacts. Les 12 démarrages de contrôle ont tous réussi, sans nouvel essai. Sur les 36 demandes qui ont suivi, 35 ont abouti ; une a été refusée (erreur 503) parce que la réserve de mémoire du moteur était atteinte. Ce refus est distinct de la panne de démarrage et sa cause n'est pas encore établie.
- **Projet mis à jour :** `android-app/app/src/main/jniLibs/arm64-v8a/libggml-htp-v81.so` est maintenant la version corrigée. Ce dossier est ignoré par Git : une autre copie du projet doit recevoir la même bibliothèque.

## 6. Débits : app officielle et Hexora

### 6.1 Modèle
L'app officielle affiche `Qwen4-35B-A3B (Q4_0, NPU)`. Elle utilise une copie du dossier de modèle d'Hexora, `qwen4-35b-a3b-q40` :
- `models/qwen4-les-hexagon.gguf`, avec les experts dans `experts-htp-tiled/` ;
- `models/Qwen4-35B-A3B-Dflash2-Q4_0.gguf` pour le brouillon.

Ces noms viennent du script de copie, du code officiel et du journal d'Hexora. Aucun journal de l'app officielle ne les confirme. Dans la 0.5.15, cette variante est classée « retirée » et n'est gardée que pour les installations existantes.

### 6.2 Mesures (génération, tok/s)

| Test | Officiel, série 1 | Officiel, série 2 | Hexora, série H0 | Écart série 1 / Hexora |
|---|---|---|---|---|
| P1 | 14,38 | 13,37 | 10,79 | +33 % |
| P2 | 18,56 | 18,46 | 15,26 | +22 % |
| SMS | 26,88 | 27,55 | 20,73 | +30 % |
| FIB | 22,63 | 22,80 | 20,28 | +12 % |
| CODE | - | 19,76 | 19,30 | +2 % (série 2) |

Réserves :
- Il n'y a qu'un passage par série et par test. D'autres passages d'Hexora à `p_min` 0,30 atteignent 12,19 sur P1 et 16,75 sur P2.
- Seul SMS compare des réponses de longueur proche (281 et 277 jetons). Hexora était limité à 48, 64 ou 200 jetons sur les autres tests.
- Le téléphone était à 38,9-41,0 °C pour l'officiel et à 36,9 °C pour Hexora.
- L'Hexora mesuré est l'ancien moteur (`0b53a803`), avant la fusion avec la 0.5.15.

### 6.3 Ce que montrent les deux APK
- App officielle : MobiInfer 0.5.15, versionCode 35.
- Hexora `0b53a803` n'a pas 327 commits présents dans la 0.5.15.
- Compilateur DSP : clang 21.0.04 pour l'officiel, 19.0.07 pour Hexora.
- Réglages présents seulement dans l'officiel : élagage du brouillon (`LLAMA_SPEC_PRUNE_*`), profondeur variable (`LLAMA_SPEC_DEPTH_*`), fusion d'étapes (`LLAMA_DFLASH_FUSED_INJECT_DENOISE`), partage des lectures d'experts (`LLAMA_MOE_IO_CHUNK_STEAL`).
- Aucun de ces écarts n'a été mesuré séparément. La cause de la différence de vitesse n'est donc pas établie.
- REA a servi à identifier les fichiers, la signature et les dépendances. Le désassemblage vient des outils du SDK Hexagon.

## 7. Reste à faire
1. ~~Installer l'app corrigée, puis faire une dizaine de démarrages de contrôle.~~ Fait : 12 sur 12.
2. ~~Remplacer la bibliothèque dans `jniLibs`.~~ Fait le 30/12.
3. Signaler tout de suite la mort du moteur au client HTTP, au lieu d'attendre 30 s. Non corrigé.
4. Tester le correctif avec `p_min` 0,30 et le cache à 96.
5. Refaire la comparaison de vitesse à température et longueur de réponse égales, sans autre test en parallèle.

## 8. Fichiers

### Dans ce dépôt
| Chemin | Contenu |
|---|---|
| `docs/66-PANNE-DEMARRAGE-QWEN-ET-COMPARAISON-OFFICIEL-2026-12-30.md` | Ce rapport |
| `artifacts/demarrage_qwen_essais_20261230.txt` | Relevé des 66 démarrages |

### Sur le PC
| Chemin | Contenu |
|---|---|
| `I:\hexora\Mobiinfer-demarrage` | Copie de travail du moteur, branche du correctif |
| `I:\hexora\Mobiinfer-demarrage\ggml\src\ggml-hexagon\htp\matmul-ops.c` | Fichier corrigé |
| `I:\hexora-bench\fork-0515` | Fusion Hexora et MobiInfer 0.5.15, correctif reporté |
| `I:\hexora\hexora-harness\android-app\app\build\outputs\apk\debug\app-debug.apk` | APK de base |
| `I:\hexora-bench\apk\com.mobiinfer.demo.apk` | APK officiel analysé |
| `I:\hexora-bench\apk\com.hexora.harness.apk` | APK Hexora analysé, antérieur à 13:57 |
| `I:\hexora-bench\results\app_officielle_20261230_1237.json` | Officiel, série 1 |
| `I:\hexora-bench\results\app_officielle_20261230_1250.json` | Officiel, série 2 |
| `I:\hexora-bench\results\w3_20261230_1225.json` | Hexora, série H0 |
| `I:\hexora-bench\results\ordre_20261230_1203.json` et `dcache_20261230_1241.json` | Autres passages d'Hexora |

### Dossier de notes partagé
`%APPDATA%\Claude\side-session-notes\local_601cb8fb-815b-4bfa-8fb0-b289d8c08763\`

| Fichier | Contenu |
|---|---|
| `demarrage-moteur-qwen.md` | Note technique |
| `libggml-htp-v81-fix-demarrage.so` | Bibliothèque DSP corrigée |
| `hexora-fix-demarrage.apk` | App corrigée, installée le 30/12 à 16:03 |
| `essais-forces.log`, `essais-naturels.log` | Journaux bruts |
| `valide.py`, `coldloop_v2.py` | Scripts d'essai |
| `bskel.sh`, `verif.sh` | Compilation et contrôle du code DSP |
| `sonde-demarrage.patch` | Sonde de diagnostic, à ne pas intégrer |

### Sur le téléphone
| Chemin | État |
|---|---|
| `/data/user/0/com.hexora.harness/files/skel_essai/` | Reste d'un essai du matin, sans effet |
| `/data/user/0/com.hexora.harness/files/debug_env.properties.abtest-1202` | Reste d'un essai du matin, sans effet |

### Empreintes SHA-256
| Fichier | SHA-256 |
|---|---|
| Bibliothèque DSP corrigée | `b46ff4520f657fc56e71aba29add6dd9388ac2be0de20e4f6d59fc8281dc4f26` |
| Bibliothèque témoin | `8e078770a096cc163cab57c32620f3ef33d7e8700a52a7b1541b3468d899c09d` |
| APK de base | `128db1ce3025e2eb57f389977a014f3c38a6ce48caa97e519fb16d6287a283e3` |
| APK corrigé | `929901140b8d1d4d236c3078c98c7f1b66a07b36aadde83443144d1cae5636a8` |
| APK officiel 0.5.15 | `44d89bb1b0d99dc5436834f54ff6c9327749b0a09e7146a4fa401b958cf6e815` |
