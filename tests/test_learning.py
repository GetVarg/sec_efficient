import pytest

torch = pytest.importorskip("torch")
from coord_seg_sla.learning.features import Frame, FeatureScale, GROUP_FIELDS, LINK_FIELDS
from coord_seg_sla.learning.model import ManagementTransformer


def test_scaling_and_missingness():
    scale = FeatureScale(["hosts", "alert"])
    scale.fit(torch.tensor([[2., 0.], [4., 1.]]))
    result = scale(torch.tensor([[float("nan"), 1.], [0., 0.]]))
    torch.testing.assert_close(result, torch.tensor([[0., 1., 1., 0.], [-3., 0., 0., 0.]]))


@pytest.mark.parametrize("conditioned", [False, True])
def test_causal_equivariant_policy(conditioned):
    torch.manual_seed(7)
    model = ManagementTransformer(width=8, heads=2).eval()
    frames = [Frame(torch.randn(2, len(GROUP_FIELDS)), torch.randn(1, len(LINK_FIELDS)),
                    torch.ones(2, 1, dtype=torch.bool)) for _ in range(3)]
    idle, intervention = (0, None, None), (9, 0, None)
    model.group_scale.fit(torch.cat([frame.groups for frame in frames]))
    model.link_scale.fit(torch.cat([frame.links for frame in frames]))
    previous = [idle, intervention, idle]
    returns = torch.tensor([1., 2., 3.]) if conditioned else None
    encoded = model(frames, previous, returns)
    prefix = model(frames[:2], previous[:2], returns[:2] if conditioned else None)
    torch.testing.assert_close(encoded[:2], prefix)
    changed = frames[:-1] + [Frame(frames[-1].groups + 5, frames[-1].links - 2, frames[-1].active_edges)]
    changed_returns = returns.clone() if conditioned else None
    if conditioned:
        changed_returns[-1] += 9
    alternative = model(changed, previous[:-1] + [intervention], changed_returns)
    assert torch.equal(encoded[:-1], alternative[:-1])
    assert encoded.shape == (3, 3, 8)
    reordered = [Frame(f.groups.flip(0), f.links, f.active_edges.flip(0)) for f in frames]
    other = model(reordered, [idle, (9, 1, None), idle], returns)
    torch.testing.assert_close(encoded[:, [1, 0, 2]], other)
    loss = model.imitation_loss(encoded, [[idle, intervention]] * 3, [intervention, idle, idle])
    loss.backward()
    assert torch.isfinite(loss)
    assert model.group_input.weight.grad.abs().sum() > 0


def test_shared_spatial_passes():
    model = ManagementTransformer(width=64).eval()
    assert sum(p.numel() for p in model.spatial.parameters()) == 16896
    assert not hasattr(model, "refine")
    frames = [Frame(torch.randn(2, len(GROUP_FIELDS)), torch.randn(1, len(LINK_FIELDS)),
                    torch.ones(2, 1, dtype=torch.bool))]
    model.group_scale.fit(torch.cat([frame.groups for frame in frames]))
    model.link_scale.fit(torch.cat([frame.links for frame in frames]))
    previous = [(0, None, None)]
    outputs = []
    layer = model.spatial[0]
    hook = layer.register_forward_hook(lambda module, inputs, out: outputs.append(out[0].detach().clone()))
    with torch.no_grad():
        model(frames, previous)
        layer.norm.bias[0].add_(2.)
        model(frames, previous)
    hook.remove()
    assert len(outputs) == 4
    assert not torch.equal(outputs[0], outputs[2])
    assert not torch.equal(outputs[1], outputs[3])


def test_default_width_and_heads():
    model = ManagementTransformer()
    attention = model.temporal.layers[0].self_attn
    assert (attention.embed_dim, attention.num_heads) == (48, 4)
    assert attention.embed_dim % attention.num_heads == 0


def test_tail_compression_and_row_order():
    values = torch.linspace(.15, .35, 96).tolist() + [-30., -100., 0., float("nan")]
    rows = torch.tensor(values)[:, None].repeat(1, 3)
    rows[:, 1] = 5
    rows[:, 2] = float("nan")
    scale = FeatureScale(["relative_latency_s", "latency_s_transaction_n", "margin_loss"])
    scale.fit(rows)
    output = scale(rows)
    assert output[:96, 0].abs().max() < 3
    assert output[:, 0].abs().max() < 10
    assert output.isfinite().all() and output[-1, 3] == 1
    assert scale.log_scale[1] == 1
    scale.fit(rows[torch.randperm(len(rows))])
    assert torch.equal(output, scale(rows))


def test_fitted_state_survives_checkpoint():
    scale = FeatureScale(["hosts"])
    rows = torch.ones(2, 1)
    with pytest.raises(RuntimeError, match="linhas de treino"):
        scale(rows)
    scale.fit(rows)
    restored = FeatureScale(["hosts"])
    restored.load_state_dict(scale.state_dict())
    assert restored.fitted and torch.equal(restored(rows), scale(rows))


def test_return_scale_and_invalid_values():
    model = ManagementTransformer(width=8, heads=2)
    assert model.return_scale.item() == 1
    model.fit_returns(torch.tensor([0., 4.]))
    assert model.state_dict()["return_scale"].item() == 2
    model.fit_returns([7.])
    assert 0 < model.return_scale.item() < 1e-6
    frame = Frame(torch.ones(1, len(GROUP_FIELDS)), torch.ones(1, len(LINK_FIELDS)),
                  torch.ones(1, 1, dtype=torch.bool))
    model.group_scale.fit(frame.groups)
    model.link_scale.fit(frame.links)
    for invalid in (float("nan"), float("inf")):
        with pytest.raises(ValueError, match="finitos"):
            model([frame], [(0, None, None)], torch.tensor([invalid]))


def test_c_dur_suave_sem_salto_no_limite():
    """dur_soft=0 reproduz o C_dur binário; dur_soft=τ conta min(1, u/τ) por grupo, contínuo no limite."""
    from coord_seg_sla.learning.reward import RewardConfig, window_terms
    classes = {n: dict(tolerable_latency_s=0.1, tolerable_jitter_s=0.1, tolerable_loss=0.1, sla_class="padrao")
               for n in ("a", "b")}
    cen = dict(classes=classes, topology={"h0": dict(default_path_switch="a"), "h1": dict(default_path_switch="b")},
               reserve=2)
    res = dict(replicas={"a": 1, "b": 1})

    def termos(excesso_a, cfg):
        obs = dict(sla=[[0, -excesso_a, 0.05, 0.05], [0, 0.05, 0.05, 0.05]])
        return window_terms(cen, obs, res, cfg)

    binario, suave = RewardConfig(), RewardConfig(dur_soft=0.25)
    assert termos(1e-6, binario)[1] == 0.5          # 1 μs acima do limite: o grupo conta INTEIRO
    assert termos(1e-6, suave)[1] < 1e-4            # suave: quase nada
    assert termos(0.5, suave)[1] == 0.5             # bem acima do limite: conta inteiro também
    assert termos(-0.01, binario)[1] == termos(-0.01, suave)[1] == 0.0
    assert termos(0.02, binario)[0] == termos(0.02, suave)[0]    # a magnitude não muda
