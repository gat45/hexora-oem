# HX60 — mesures et fonctions OEM

Le menu Performances lit localement deux fichiers indépendants, de 32 Mio maximum chacun. Inclure frontend/hx60.mjs dans les assets lors de la reconstruction du harnais.

- Une réponse JSON brute de /completion contenant les identifiants finaux et les compteurs concordants permet le calcul (N − 1) × 1000 / predicted_ms. Le débit du chat provient du fournisseur. Les fragments SSE ne représentent pas des tokens individuels.
- Une trace HX47T1 résident HX59 avec HX47P et HX47D permet de choisir une époque et une ligne. Pour le bras 7, HX47R indique les écarts Down par expert GPU. Le HTP fournit la sortie. Les temps de lot incluent les deux lignes, la quantification est comprise dans le temps kernel. Le journal de vitesse HX59B seul ne décrit pas les rangs.
- La vue aide au diagnostic. Conserver tools/hx59/hx59.py pour la décision de parité et les comparaisons de débit.

## Recoupement avec les observations historiques du CPH2747

[Présence de Google AICore](https://github.com/gat45/memoirMd/blob/452e20c6/rapports/app/RAPPORT_AICORE_OP15_2026-10-13.md). Une génération nécessite un état ML Kit disponible puis une réponse non vide.

[Essai du fournisseur AI Unit](https://github.com/gat45/memoirMd/blob/452e20c6/rapports/geniex_harness/bench_results/RAPPORT_AIUNIT_PROVIDER_TEST_20261023.md). Le code 802 a signalé un refus d’autorisation durant cet essai. La présence du paquet ne garantit aucun accès direct.

[Observation de la traduction ColorOS](https://github.com/gat45/memoirMd/blob/452e20c6/rapports/docs/rea_investigations/RAPPORT_QNN_HTP_TRANSLATE_OCR_20261015.md). Un appel réseau a été observé en mode Texte. Le pont ne sélectionne pas les langues. Vérifier translated et le contenu retourné avant de compter une réussite.
