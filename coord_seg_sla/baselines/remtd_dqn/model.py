from ..q_model import build_network


def prepare(width, actions):
    """Constrói uma rede Q para o catálogo de ações por entidade."""
    return build_network(width, actions, (64, 64))
