from dataclasses import dataclass, field


@dataclass
class Config:
    num_agents: int = 3
    num_rounds: int = 5
    code_length: int = 12
    fragment_length: int = 3
    fragment_stride: int = 3   # non-overlapping: each fragment covers unique positions
    rep_reward: int = 1
    rep_penalty: int = 2
    budget_usd: float = 1.0
    default_model: str = "qwen-turbo"
    log_dir: str = "game_logs"
    output_dir: str = "output"
    model_assignment: dict = field(default_factory=dict)
    round_delay_seconds: float = 3.0   # pause between rounds for observability

    def __post_init__(self):
        if self.num_agents < 3:
            raise ValueError("num_agents must be >= 3")
        if self.code_length < self.fragment_length:
            raise ValueError("code_length must be >= fragment_length")

    def model_for(self, agent_id: str) -> str:
        return self.model_assignment.get(agent_id, self.default_model)
