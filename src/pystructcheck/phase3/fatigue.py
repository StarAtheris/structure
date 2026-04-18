"""Fatigue checks scaffold (Phase 3)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FatigueCycleBlock:
    """Cycle block for cumulative fatigue damage calculations."""

    cycles_applied: float
    cycles_to_failure: float


@dataclass(frozen=True, slots=True)
class FatigueResult:
    """Output for cumulative fatigue damage checks."""

    cumulative_damage: float
    passes: bool
    report: list[str]


class FatigueMinerRuleChecker:
    """Evaluate fatigue by linear cumulative damage (Miner's rule)."""

    def verify(self, cycle_blocks: list[FatigueCycleBlock]) -> FatigueResult:
        """Compute cumulative damage ``D = sum(n_i / N_i)``."""
        if not cycle_blocks:
            raise ValueError("cycle_blocks must not be empty.")

        damage = 0.0
        report: list[str] = ["Miner fatigue damage accumulation:"]
        for index, block in enumerate(cycle_blocks, start=1):
            if block.cycles_applied < 0.0 or block.cycles_to_failure <= 0.0:
                raise ValueError("Invalid cycle block values.")
            contribution = block.cycles_applied / block.cycles_to_failure
            damage += contribution
            report.append(
                f"Block {index}: n={block.cycles_applied:.3f}, N={block.cycles_to_failure:.3f}, n/N={contribution:.6f}"
            )

        report.append(f"Cumulative damage D = {damage:.6f}")
        report.append("Pass if D <= 1.0")
        return FatigueResult(cumulative_damage=damage, passes=damage <= 1.0, report=report)
