# Automated SL Root-Cause Miner Insights (`V11`)

Generated automatically by `src/analytics/sl_miner.py` using Shallow Rule Discovery (`SL_Lift >= 1.45`) and Counterfactual Limit-POI Calibration.

## XAU/USD (`N=33`, `SL=16` / `48.48%`)
- **Failure Buckets:** `{'SL_ADVERSE_REGIME': 11, 'SL_PROFIT_GIVEBACK': 5, 'WIN_OR_BEP': 17}`
- **Calibrated Passive Limit-POI Offset:** **`0.38R`**

### Top Toxic SL Signatures (High SL Lift)
| Rule | N | SL | Cond SL % | Base SL % | SL Lift | Recommended Action |
|---|---:|---:|---:|---:|---:|---|
| `4H_BULL & CHOP_LOW(<=50)` | 9 | 7 | 77.8% | 48.5% | **1.6x** | Gate/Require Limit-POI or block `4H_BULL & CHOP_LOW(<=50)` (SL Lift 1.60x on N=9) |

### Top Protective / High-WR Signatures (Low SL Lift)
| Rule | N | SL | Cond SL % | Base SL % | SL Lift |
|---|---:|---:|---:|---:|---:|
| *(None)* | — | — | — | — | — |

## BTC/USDT (`N=51`, `SL=24` / `47.06%`)
- **Failure Buckets:** `{'WIN_OR_BEP': 27, 'SL_ADVERSE_REGIME': 14, 'SL_WICK_STOPHUNT': 2, 'SL_PROFIT_GIVEBACK': 8}`
- **Calibrated Passive Limit-POI Offset:** **`0.38R`**

### Top Toxic SL Signatures (High SL Lift)
| Rule | N | SL | Cond SL % | Base SL % | SL Lift | Recommended Action |
|---|---:|---:|---:|---:|---:|---|
| *(No toxic rule above lift threshold)* | — | — | — | — | — | — |

### Top Protective / High-WR Signatures (Low SL Lift)
| Rule | N | SL | Cond SL % | Base SL % | SL Lift |
|---|---:|---:|---:|---:|---:|
| `CHOP_HIGH(>50)` | 9 | 3 | 33.3% | 47.1% | **0.71x** |
| `4H_BEAR & CHOP_HIGH(>50)` | 6 | 2 | 33.3% | 47.1% | **0.71x** |
| `session == LONDON_KZ & side == SHORT` | 12 | 4 | 33.3% | 47.1% | **0.71x** |
