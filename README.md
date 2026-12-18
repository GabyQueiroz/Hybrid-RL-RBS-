# Hybrid RL-RBS Irrigation Control

This repository contains the code package for a hybrid irrigation-control approach that combines:

- Proximal Policy Optimization (PPO) for reinforcement-learning-based irrigation decisions.
- Rule-Based System (RBS) logic for operational refinement and interpretable irrigation scheduling.
- AquaCrop-OSPy simulations for crop-growth, water-use, and productivity evaluation.

## Hybrid Workflow

The hybrid PPO+RBS workflow is organized around three stages:

1. PPO learning
   - `RL-PPO.py` implements a PPO agent integrated with AquaCrop-OSPy.
   - The actor and critic use two fully connected layers with 256 neurons, LayerNorm, ReLU activation, and orthogonal initialization.
   - The agent uses a 22-dimensional state vector with temporal, hydrological, climatic, and phenological variables.
   - The PPO setup uses a learning rate of `2e-4`, batch size `64`, six epochs per update, clip range `0.15`, entropy coefficient `0.05`, discount factor `0.99`, GAE lambda `0.95`, and KL early stopping at `0.05`.

2. Operational RBS and hybrid control
   - `hybrid_controller.py` implements the two-stage workflow described in the study: daily PPO depth recommendation followed by RBS refinement and distribution across configured irrigation slots.
   - The RBS filters decisions by control-unit identifier, applies crop-stage configuration, computes daily water balance, evaluates observed and forecast rainfall, adjusts for soil moisture, enforces daily and per-slot limits, and publishes auditable decision payloads.
   - `RBS-1.py` and `RBS-2.py` are retained as standalone rule-based simulation scripts.

3. Productivity and water-use comparison
   - `CompareProductivity.py` compares irrigation strategies through AquaCrop simulations.
   - The comparison focuses on fresh yield, dry yield, potential yield, and seasonal irrigation depth.

## Main Files

- `RBS-1.py`: baseline rule-based irrigation scheduling.
- `RBS-2.py`: enhanced RBS scheduling with dynamic environmental conditions.
- `RL-PPO.py`: PPO-based reinforcement learning irrigation controller.
- `hybrid_controller.py`: cloud-oriented hybrid PPO+RBS decision layer.
- `CompareProductivity.py`: simulation-based comparison between RBS and RL/PPO irrigation strategies.
- `irrigation_soil.py`: soil-moisture-oriented AquaCrop simulation support.

## Requirements

Install the main dependencies with:

```bash
pip install aquacrop gym numpy pandas torch matplotlib seaborn rule-engine openpyxl
```

## Reproducibility Notes

The PPO training script defaults to 8,000 episodes using 30-day sampled climate windows. During inference, the deterministic actor mean is used as the daily irrigation recommendation. Hybrid operation should pass this daily recommendation to `hybrid_controller.build_hybrid_schedule`, together with the current control-unit configuration and meteorological snapshot.


## Revision note (December 2026)

`RL-PPO.py` was updated for the revised manuscript. Each change is marked `FIX (revision)`:

- PPO updates now use 2048 transitions accumulated over several 30-day episodes (`ROLLOUT_STEPS`). Before this change, an episode of 30 steps was smaller than the minibatch of 64, so no update was run.
- Compatibility with AquaCrop-OSPy 3.0.12:
  - fallow crop structure;
  - initial water content in all four soil layers;
  - planting date equal to the first day of each climate slice;
  - one extra simulated day so that the last day is stored.

The five training seeds (1–5) reported in the revised manuscript were run with this version (Python 3.10, PyTorch 2.10 CPU, AquaCrop-OSPy 3.0.12).
