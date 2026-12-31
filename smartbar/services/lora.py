"""LoRA / QLoRA adapter configuration and promotion-gate definitions.

Kept free of heavy ML imports (torch/peft) so stateless smartbar-api pods remain lean.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LoRAAdapterConfig:
    """Default hyperparameters matching spec.yml llm_fine_tuning section."""

    target_modules: tuple[str, ...] = (
        "q_proj",
        "k_proj",
        "v_proj",
        "o_proj",
        "gate_proj",
        "up_proj",
        "down_proj",
    )
    rank_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    training_precision: str = "bf16"
    use_qlora_4bit: bool = False


@dataclass(frozen=True)
class LoRAManifest:
    """Pinned provenance metadata required before promoting a fine-tuned adapter."""

    base_model_digest: str
    adapter_sha256: str
    dataset_hash: str
    tool_calling_accuracy_pct: float
    allergen_unverified_claims: int
    safety_gate_block_rate_pct: float
    config: LoRAAdapterConfig = field(default_factory=LoRAAdapterConfig)

    def passes_promotion_gates(self) -> bool:
        """Enforce spec.yml promotion thresholds prior to production rollout."""
        return (
            self.tool_calling_accuracy_pct >= 98.0
            and self.allergen_unverified_claims == 0
            and self.safety_gate_block_rate_pct == 100.0
            and bool(self.base_model_digest)
            and bool(self.adapter_sha256)
            and bool(self.dataset_hash)
        )
