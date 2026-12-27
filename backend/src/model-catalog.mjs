/**
 * Catalogue des modèles téléchargeables — repris des dépôts publics utilisés par MobiInfer
 * (ModelScope `fengerhu1/...`, manifeste `SHA256SUMS` avec SHA-256 par fichier).
 * Les téléchargements sont écrits dans /sdcard/HexoraModels/<id>/ et deviennent
 * automatiquement visibles dans /api/shared-models (même disque, zéro copie).
 */
export const MODEL_CATALOG = [
  {
    id: 'qwen4-35b-a3b-q40', name: 'Qwen4-35B-A3B (Q4_0, NPU)', family: 'Qwen4-35B-A3B', quant: 'Q4_0',
    totalBytes: 33245277855, msRepo: 'fengerhu1/Qwen4-35B-A3B-gguf-hexagon-q4_0', manifestFile: 'SHA256SUMS',
    note: '40 couches experts Q4_0 + dense Fast-LES + DFlash2 + mmproj — qualité max (~33,2 Go)',
  },
  {
    id: 'qwen4-35b-a3b', name: 'Qwen4-35B-A3B (Q3_K Compact, NPU)', family: 'Qwen4-35B-A3B', quant: 'Q3_K',
    totalBytes: 28936224386, msRepo: 'fengerhu1/Qwen4-35B-A3B-gguf-hexagon-q3k-compact', manifestFile: 'SHA256SUMS',
    note: 'Q3_K compact v2 (~28,9 Go)',
  },
  {
    id: 'qwen4-35b-a3b-q2k', name: 'Qwen4-35B-A3B (Q2_K, NPU)', family: 'Qwen4-35B-A3B', quant: 'Q2_K',
    totalBytes: 25504863028, msRepo: 'fengerhu1/Qwen4-35B-A3B-gguf-hexagon-q2k', manifestFile: 'SHA256SUMS',
    note: 'Q2_K + imatrix (~25,5 Go), sélection par défaut MobiInfer',
  },
  {
    id: 'qwen4-35b-a3b-gsq-rco-q3k', name: 'Qwen4-35B-A3B (Max IQ — GSQ-RCO Q3_K, NPU)', family: 'Qwen4-35B-A3B', quant: 'Q3_K',
    totalBytes: 28986894129, msRepo: 'fengerhu1/Qwen4-35B-A3B-gguf-hexagon-gsq-rco-q3k', manifestFile: 'SHA256SUMS',
    note: 'Q8_0 dense + experts mixtes GSQ-RCO (~29,0 Go)',
  },
  {
    id: 'qwen35-35b-a3b-q2k', name: 'Qwen3.5-35B-A3B (Q2_K, NPU)', family: 'Qwen3.5-35B-A3B', quant: 'Q2_K',
    totalBytes: 14865566116, msRepo: 'fengerhu1/Qwen3.5-35B-A3B-gguf-hexagon-q2k', manifestFile: 'SHA256SUMS',
    note: '41 couches experts + DSpark (~14,9 Go)',
  },
  {
    id: 'qwen35-35b-a3b-q3km', name: 'Qwen3.5-35B-A3B (Q3_K_M, NPU)', family: 'Qwen3.5-35B-A3B', quant: 'Q3_K_M',
    totalBytes: 20246758210, msRepo: 'fengerhu1/Qwen3.5-35B-A3B-gguf-hexagon-q3km', manifestFile: 'SHA256SUMS',
    note: '41 couches experts (~20,2 Go)',
  },
  {
    id: 'qwen35-35b-a3b', name: 'Qwen3.5-35B-A3B (Q4_K_M, NPU)', family: 'Qwen3.5-35B-A3B', quant: 'Q4_K_M',
    totalBytes: 24873673131, msRepo: 'fengerhu1/Qwen3.5-35B-A3B-gguf-hexagon', manifestFile: 'SHA256SUMS',
    note: 'Vision + texte, DSpark (~24,9 Go)',
  },
  {
    id: 'minicpm5-15b-a2.5b-q3k-compact', name: 'MiniCPM5-15B-A2.5B (Q3_K Compact, NPU)', family: 'MiniCPM5-15B', quant: 'Q3_K',
    totalBytes: 7072318825, msRepo: 'fengerhu1/MiniCPM5-15B-A2.5B-gguf-hexagon-q3k-compact', manifestFile: 'SHA256SUMS',
    note: 'Texte seul, 27 couches experts + DSpark (~7,1 Go) — le plus léger',
  },
  {
    id: 'minicpm5-15b-a2.5b-q40', name: 'MiniCPM5-15B-A2.5B (Q4_0, NPU)', family: 'MiniCPM5-15B', quant: 'Q4_0',
    totalBytes: 8877180247, msRepo: 'fengerhu1/MiniCPM5-15B-A2.5B-gguf-hexagon-q40', manifestFile: 'SHA256SUMS',
    note: 'Texte seul, 27 couches experts (~8,9 Go)',
  },
  {
    id: 'q2k-full', name: 'MiniCPM-V-4.7 35B-A3B (Q2_K, NPU)', family: 'MiniCPM-V-4.7', quant: 'Q2_K',
    totalBytes: 12085731803, msRepo: 'fengerhu1/MiniCPM-V-4.7-35B-A3B-gguf-hexagon-q2k', manifestFile: 'SHA256SUMS',
    note: 'Texte seul, 40 couches experts + DSpark (~12,1 Go)',
  },
  {
    id: 'minicpm-v-4_7', name: 'MiniCPM-V-4.7 35B-A3B (Q3, NPU)', family: 'MiniCPM-V-4.7', quant: 'Q3',
    totalBytes: 19315173512, msRepo: 'fengerhu1/MiniCPM-V-4.7-35B-A3B-gguf-hexagon', manifestFile: 'SHA256SUMS',
    note: 'Multimodal vision + vidéo + DSpark (~19,3 Go)',
  },
  {
    id: 'sage-a1.5', name: 'Sage-A1.5 35B-A3B (Q4_K_M, NPU)', family: 'Sage-A1.5', quant: 'Q4_K_M',
    totalBytes: 24862408763, msRepo: 'fengerhu1/Sage-A1.5-gguf-hexagon', manifestFile: 'SHA256SUMS',
    note: 'Agentique vision + texte, 41 couches (~24,9 Go)',
  },
  {
    id: 'qwen3-30b-a3b', name: 'Qwen3-30B-A3B (Q4_K_M, NPU)', family: 'Qwen3-30B-A3B', quant: 'Q4_K_M',
    totalBytes: 20331058440, msRepo: 'fengerhu1/Qwen3-30B-A3B-gguf-hexagon', manifestFile: 'SHA256SUMS',
    note: 'Texte seul, 48 couches experts (~20,3 Go)',
  },
];

export function getCatalogModel(id) {
  return MODEL_CATALOG.find((m) => m.id === id) || null;
}

export function defaultModelsRoot() {
  return process.env.HEXORA_MODELS_DIR || '/sdcard/HexoraModels';
}
