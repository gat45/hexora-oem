# Rapport unique Qwen4 / Snapdragon / Hexora (v2) — lecture et intégration

Source : `Rapport_unique_Qwen4_Snapdragon_Hexora_ASCII_v2.md` (215 673 octets, 6 151 lignes,
SHA-256 `3BD5277E4F90E1BA09F909DAD4AC43CF458696598471B844C996966B03965FAA`).
Rapport de consolidation documentaire daté du 27/12/2026 : **aucun nouveau test physique** dans
le rapport ; les chiffres historiques (Hexora NPU/GPU, ToRc, MobiInfer Q4/Q2_K, etc.) ne sont pas
homogènes et ne sont pas tous revalidés.

## 1. Ce que le rapport confirme et ce qu'il ne faut pas surinterpréter

- **Référence Q4** : l'utilisateur mesure ~15 tok/s (MobiInfer Q4). Les 76,7 tok/s publics sont
  Q2_K + spéculatif ; les 38,6 tok/s Q4_0 sont une autre configuration. Les écarts ne sont pas
  attribuables au seul disque.
- **Cibles 18–24 tok/s, 30, 40** : objectifs de travail, non mesurés. Confiance déclarée 0,70 pour
  18–24 et 0,30 pour 40 sans MTP. Aucun gain cumulatif n'est déclaré sans mesure.
- **UFS / zero-copy** : les chiffres Hexora (QD, 3180–3748 MiB/s, RPCMEM, cache) sont historiques.
  `DIRECT SLOT` RPCMEM n'est pas prouvé sur CPH2747 ; PFNMAP peut imposer un bounce/buffer.
  Ne pas installer de pilote Vivo ni modifier firmware/protections thermiques/sauvegardes.
- **MobiInfer 0.5.12** possède déjà prepack, mapping persistant, cache, etc. ; les propositions
  P0/P1/P2 de la section 9.1 d'A3 sont un plan de fork, pas des PR terminées.

## 2. Points intégrés dans Hexora Harness

### 2.1 Cycle de vie / instrumentation HX40 (section 5 du rapport + doc 07)

- `HX40 READ_A/READ_B`, `HX40 INVALID`, `HX40 RECOVER` déjà instrumentés et testés sur CPH2747 :
  après reload same-process, `READ_A = INVALID = -1067909120` couche 0 rang 0.
- **Correction importante** : `HTP_STATUS_OK = 1` ; `err=1` dans `HX40 RECOVER` est l'état **sain**,
  pas une erreur. `fatal=0 action=0` partout : #544 n'a rien à récupérer ; le défaut est dans la
  reconstruction/lecture du routage ou du tampon `scratch_experts` au reload, pas une session DSP
  en erreur.
- **Sonde TOP8** ajoutée (`HEXORA_TRACE_TOP8=1` dans `llama-context.cpp`, activable via
  `POST /qwen/route-trace {"enable":false,"top8":true}`) : testée sur appareil, active dans les
  logs, mais aucune ligne `HX40 TOP` émise sur ce chemin (tenseur probablement fusionné/côté HTP) ;
  le mode échoue plus tôt (`llama_decode=-3`). La trace incomplète n'est pas utilisée pour
  conclure une absence de routage. Mode désactivé et marqueurs nettoyés après test.
- Suite proposée par le rapport : identifiants `session_id/allocation_id/generation/graph_id`,
  hash/offsets/strides des buffers, ou isolation du moteur dans un processus dédié.

### 2.2 Checkpoints de mission (A1 §19, §27)

- Ajout des outils `mission_checkpoint` et `mission_status` : objectif, faits, hypothèses, tests
  faits/restants, contradictions, confiance, prochain test, snapshot de rapport, horodatage.
- Chaque tâche agent persiste aussi `task.checkpoint` (`status`, `goal`, `stepsDone`, `pending`,
  `nextAction`, `reason`) aux transitions confirmation en attente, complétion, troncature,
  échéance et plafond. But : reprendre sans refaire l'analyse, sans exposer de jeton.

### 2.3 Mémoire / preuves / provenance (A1 §20–22)

- Déjà en place depuis docs 15/16 : faits horodatés avec provenance et supersession, registre de
  preuves séparé, abstention, couverture RAG par manifeste, tags de source.
- Non implémenté : graphe persistant de relations, embeddings sémantiques, score hybride complet
  (`lexical + semantic + graph_distance + version/device/source/recency - contradiction`),
  monde device structuré complet (le pont expose `op15_status`, `mem_sample`, thermique, etc.
  mais pas un fichier `DEVICE` unique).

### 2.4 Outils du Security Scout (A1 §18)

- La liste `elf_fingerprint`, `elf_symbol_scan`, `kernel_cve_matcher`, `selinux_reachability`,
  `qnn_context_inspector`, etc. n'est pas implémentée dans cette passe ; le harnais fournit
  déjà `op15_status`, `mem_sample`, `root_*`, `device_shell`, `evidence_*`, `rag_coverage`.
- Principe retenu et rappelé : le LLM propose, les outils et le registre de preuves portent la
  vérité ; ne jamais transformer symbole/CVE/crash en vulnérabilité prouvée sans reachability.

## 3. Mesures et limites

- Backend : **28/28 tests** (`node --test`), dont checkpoint mission, contrat strict Hexora Q40,
  mémoire/temporal/abstention, troncature/refus/échéance, réparation texte par segment.
- Appareil CPH2747 : Qwen4 prêt après relance propre, backend Node non-root actif, traces
  désactivées ; `diag/sample` PSS/zram/24 zones thermiques/Node séparé opérationnel.
- APK : `I:\hexora\clone-compare\hexora-harness.apk`
  SHA-256 `16D9FA32E940705AC80B2839530A2EC9410B854A57C84A8E388F4E2686013302`
  (86 991 973 octets ; HX41 + POISONNED inclus, voir doc 18).
- Native : `libllama.so` 5 285 528 o SHA-256 `75031888…` (TOP8 inclus, inactif par défaut) ;
  `libggml-hexagon.so` 1 574 072 o SHA-256 `D4532817…`.
- Aucun poids, backup, APK original MobiInfer, firmware ou protection thermique modifié.
