# 87 ? HX53 : suspension des 270 tests et correctifs d'audit ? 2026-12-31

## D?cision
Les 270 tests sont suspendus. Aucune campagne de 270 g?n?rations n'a ?t?
lanc?e. Aucun benchmark mat?riel HX53 n'est revendiqu?.

## Correctifs appliqu?s (harnais)
- `LLAMA_MOE_VERIFY_CRC_ONCE=0` est d?sormais impos? et v?rifi? dans
  `requested.json` pour tous les essais HX53 (CRC syst?matique).
- L'oracle temporel `events()` ne pr?sente plus `before_demand_ns` comme un
  recouvrement : il distingue :
  - `before_demand_ns` : pr?paration avant demande (non suffisante) ;
  - `overlap_ns` / `overlap_proven` : intersection r?elle avec des intervalles
    HTP fournis explicitement, sinon `None` (non prouv?).
- Un helper `intervals_overlap()` calcule l'intersection
  max(0, min(fin_UFS, fin_HTP) - max(d?but_UFS, d?but_HTP)), sans double
  comptage si les intervalles HTP sont des intervalles r?els.
- Tests : 4/4 PASS.

## Constats d'audit conserv?s
- HX53 n'anticipe qu'un expert (kb==0) dans un tampon de 4 Mio, profondeur
  C1=8 mais une seule lecture simultan?e.
- `pread` HX53 n'utilise pas `io_budget->acquire()` (risque de contention UFS).
- `fflush` par ?v?nement sous verrou (perturbation du benchmark profil?).
- Aucune preuve de chevauchement HTP r?el : les traces HX53 ne contiennent pas
  les intervalles d'ex?cution DSP/HTP ; `overlap_proven=False` par d?faut.
- Le mode Shadow S0?S5 n'est pas encore impl?ment? dans le moteur.
- Les divergences DFlash2/C6 restent non r?solues ; HX52/C6 restent d?sactiv?s.

## Prochaine ?tape
Impl?menter S0?S5 (pr?diction sans lecture, lecture sans consommation,
comparaison octet par octet, CRC syst?matique), instrumenter les intervalles
HTP r?els et les checkpoints DFlash2, puis ex?cuter les 37 g?n?rations
pr?liminaires avant toute reprise des 270 tests.

Sorties de compilation HX53 dans `I:/hexora/Mobiinfer-Fix-warm10` non
d?ploy?es sur le t?l?phone ; aucun r?pertoire d'essai HX53 n'a ?t? lanc?.
