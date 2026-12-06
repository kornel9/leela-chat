"""BT4 bilinear future-move probe — port of leela-interp's
``BilinearSquarePredictor`` with a parametrized ``d_model`` (BT4 is 1024; the
upstream probe hardcoded 768 via ``assert X.shape[1:] == (64, 768)`` and
``assert Z.shape == (len(X), 768)``).

The model predicts a square ``y`` in ``{0..63}`` from:

- ``X``: the full 64-square residual, shape ``(n, 64, d_model)``.
- ``Z``: a per-example conditioning vector, shape ``(n, d_z)``. In the
  look-ahead "target" task ``Z`` is the residual at the *first-move target
  square* (``Moves[0]`` target), i.e. ``X[i, z_square_i, :]`` — exactly as in
  leela-interp's ``scripts/probing.py`` (``Z = X[arange, z_squares, :]``).

Low-rank bilinear logit for square ``s``:

    logit[s] = (W_x @ X[:, s, :].T) · (W_z @ Z.T) / sqrt(k) + c

with ``W_x: (k, d_model)``, ``W_z: (k, d_z)``. Trained with cross-entropy over
the 64 squares.

Everything below is dtype/shape-parametrized; no hardcoded 768. Unit tests
exercise it at d_model=1024 on synthetic separable data (no BT4 needed).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
import tqdm
from einops import einsum
from loguru import logger
from sklearn.metrics import classification_report


@dataclass
class ProbeData:
    """X / y / (optional) Z bundle for the bilinear probe.

    Attributes:
        X: ``(n, 64, d_model)`` float — per-square residuals.
        y: ``(n,)`` int in ``{0..63}`` — target square label.
        Z: ``(n, d_z)`` float — conditioning vector (required for the bilinear
            probe; for the look-ahead task it is the first-move-target residual).
        indices: ``(n,)`` int — provenance index per sample.
    """

    X: np.ndarray
    y: np.ndarray
    Z: np.ndarray | None = None
    indices: np.ndarray | None = None

    @classmethod
    def create(
        cls,
        X: np.ndarray | torch.Tensor,
        y: np.ndarray | torch.Tensor | list,
        Z: np.ndarray | torch.Tensor | None = None,
        indices: np.ndarray | None = None,
    ) -> "ProbeData":
        """Build a :class:`ProbeData`, coercing tensors/lists to numpy arrays."""
        if isinstance(X, torch.Tensor):
            X = X.cpu().numpy()
        X = np.asarray(X, dtype=np.float32)
        if isinstance(y, torch.Tensor):
            y = y.cpu().numpy()
        y = np.asarray(y)
        if isinstance(Z, torch.Tensor):
            Z = Z.cpu().numpy()
        if Z is not None:
            Z = np.asarray(Z, dtype=np.float32)
        if indices is None:
            indices = np.arange(len(X))
        return cls(X=X, y=y, Z=Z, indices=indices)

    def __len__(self) -> int:
        return len(self.X)

    def split(self, val_split: float = 0.3) -> "SplitProbeData":
        """Train/val split by leading fraction (no shuffle — caller pre-shuffles)."""
        return SplitProbeData.create(self, val_split=val_split)


@dataclass
class SplitProbeData:
    """A train/val pair of :class:`ProbeData`."""

    train: ProbeData
    val: ProbeData

    @classmethod
    def create(cls, data: ProbeData, val_split: float = 0.3) -> "SplitProbeData":
        """Split ``data`` into train/val by leading ``(1 - val_split)`` fraction.

        ``val_split=0`` yields an empty val set (matches leela-interp's driver,
        which trains on 100% and evaluates with a held-out slice it manages
        itself).
        """
        n = len(data.X)
        assert data.y.shape == (n,), data.y.shape
        n_train = int(n * (1 - val_split))

        def _slice(d: ProbeData, lo: int, hi: int) -> ProbeData:
            return ProbeData(
                X=d.X[lo:hi],
                y=d.y[lo:hi],
                Z=d.Z[lo:hi] if d.Z is not None else None,
                indices=d.indices[lo:hi] if d.indices is not None else None,
            )

        return cls(
            train=_slice(data, 0, n_train),
            val=_slice(data, n_train, n),
        )


class BilinearSquarePredictor:
    """Predicts a square ``y`` in ``{0..63}`` from ``X`` and ``Z`` (low-rank bilinear).

    ``X``: ``(n, 64, d_x)``; ``Z``: ``(n, d_z)``. The logit for square ``s`` is a
    rank-``k`` bilinear form of ``X[:, s, :]`` and ``Z``. ``d_x`` / ``d_z`` are
    read from the data at ``train`` time — no hardcoded dimension (BT4 d_model
    = 1024; the upstream probe hardcoded 768).
    """

    def __init__(self) -> None:
        self.W_x: torch.Tensor | None = None
        self.W_z: torch.Tensor | None = None
        self.c: torch.Tensor | None = None
        self.k: int | None = None
        self.sqrt_k_factor: bool = True

    def _forward(self, X_pt: torch.Tensor, Z_pt: torch.Tensor) -> torch.Tensor:
        """Compute ``(batch, 64)`` logits. Assumes the probe is trained."""
        assert self.W_x is not None and self.W_z is not None and self.c is not None
        y_pred = einsum(
            self.W_x,
            X_pt,
            self.W_z,
            Z_pt,
            "k d_x, batch square d_x, k d_z, batch d_z -> batch square",
        )
        if self.sqrt_k_factor and self.k is not None:
            y_pred = y_pred / self.k**0.5
        return y_pred + self.c

    def predict_proba(self, X: np.ndarray, Z: np.ndarray) -> np.ndarray:
        """Softmax probabilities over the 64 squares, shape ``(n, 64)``."""
        device = self.W_x.device
        with torch.inference_mode():
            X_pt = torch.as_tensor(X, dtype=torch.float32, device=device)
            Z_pt = torch.as_tensor(Z, dtype=torch.float32, device=device)
            y_pred = self._forward(X_pt, Z_pt)
            return torch.softmax(y_pred, dim=-1).cpu().numpy()

    def predict(self, X: np.ndarray, Z: np.ndarray) -> np.ndarray:
        """Argmax predicted square per example, shape ``(n,)``."""
        return self.predict_proba(X, Z).argmax(axis=-1)

    def train(
        self,
        data: SplitProbeData,
        *,
        n_epochs: int = 100,
        batch_size: int = 1024,
        weight_decay: float = 0.0,
        lr: float = 3e-4,
        k: int = 32,
        sqrt_k_factor: bool = True,
        device: str = "cpu",
        pbar: bool = True,
        seed: int | None = None,
    ) -> "BilinearSquarePredictor":
        """Train the bilinear probe by cross-entropy over the 64 squares.

        Args:
            data: :class:`SplitProbeData`; uses ``data.train`` only.
            n_epochs, batch_size, weight_decay, lr, k: optimisation hyperparams.
                ``k`` is the bilinear rank (paper default 32).
            sqrt_k_factor: divide logits by ``sqrt(k)`` (upstream default True).
            device: torch device string.
            pbar: show a tqdm progress bar.
            seed: if set, seed torch before weight init for reproducible runs.

        Returns:
            ``self`` (trained in place).
        """
        X = data.train.X
        y = data.train.y
        Z = data.train.Z
        assert Z is not None, "Bilinear probe requires Z (conditioning vector)."
        assert Z.ndim == 2, f"Z must be (n, d_z); got {Z.shape}"
        assert X.ndim == 3, f"X must be (n, 64, d_x); got {X.shape}"
        assert X.shape[1] == 64, f"X middle dim must be 64 squares; got {X.shape[1]}"
        assert len(X) == len(y) == len(Z), "X / y / Z length mismatch"

        if seed is not None:
            torch.manual_seed(seed)

        d_x = X.shape[2]
        d_z = Z.shape[1]
        self.k = k
        self.sqrt_k_factor = sqrt_k_factor

        self.W_x = torch.randn(k, d_x, device=device) / d_x**0.5
        self.W_z = torch.randn(k, d_z, device=device) / d_z**0.5
        # Set requires_grad AFTER the divide so these remain leaf tensors.
        self.W_x.requires_grad = True
        self.W_z.requires_grad = True
        self.c = torch.randn(1, device=device, requires_grad=True)

        optimizer = torch.optim.Adam(
            [self.W_x, self.W_z, self.c], lr=lr, weight_decay=weight_decay
        )

        with tqdm.trange(n_epochs, disable=not pbar) as epochs:
            for _epoch in epochs:
                running_loss = 0.0
                for i in range(0, len(X), batch_size):
                    X_batch = torch.as_tensor(
                        X[i : i + batch_size], dtype=torch.float32, device=device
                    )
                    Z_batch = torch.as_tensor(
                        Z[i : i + batch_size], dtype=torch.float32, device=device
                    )
                    y_batch = torch.as_tensor(
                        y[i : i + batch_size], dtype=torch.long, device=device
                    )
                    y_pred = self._forward(X_batch, Z_batch)
                    assert y_pred.shape == (len(y_batch), 64), y_pred.shape
                    loss = torch.nn.functional.cross_entropy(y_pred, y_batch)
                    optimizer.zero_grad()
                    loss.backward()
                    optimizer.step()
                    running_loss += float(loss.detach())
                running_loss /= max(1.0, len(X) / batch_size)
                epochs.set_postfix({"loss": running_loss})
        return self

    def validate(self, data: SplitProbeData) -> None:
        """Print a classification report on ``data.val`` (diagnostic)."""
        predictions = self.predict(data.val.X, data.val.Z)
        print(classification_report(data.val.y, predictions))


# === driver helpers (used by the pod entry point + tests) ==================


def conditioning_from_squares(X: np.ndarray, z_squares: np.ndarray) -> np.ndarray:
    """Gather ``Z = X[i, z_squares[i], :]`` — the residual at each example's
    conditioning square. Mirrors leela-interp's ``Z = X[arange, z_squares, :]``.

    Args:
        X: ``(n, 64, d_model)`` residuals.
        z_squares: ``(n,)`` int conditioning-square indices in ``{0..63}``.

    Returns:
        ``(n, d_model)`` conditioning vectors.
    """
    X = np.asarray(X)
    z_squares = np.asarray(z_squares)
    assert X.ndim == 3 and X.shape[1] == 64, X.shape
    assert z_squares.shape == (len(X),), z_squares.shape
    return X[np.arange(len(X)), z_squares, :]


def train_lookahead_probe(
    X: np.ndarray,
    y: np.ndarray,
    z_squares: np.ndarray,
    *,
    n_epochs: int = 5,
    lr: float = 1e-2,
    batch_size: int = 64,
    weight_decay: float = 0.0,
    k: int = 32,
    device: str = "cpu",
    seed: int | None = None,
    pbar: bool = False,
) -> BilinearSquarePredictor:
    """Train a look-ahead bilinear probe (target-square task).

    Defaults match leela-interp's ``scripts/probing.py`` hparams
    (n_epochs=5, lr=1e-2, batch_size=64, k=32, weight_decay=0).

    Args:
        X: ``(n, 64, d_model)`` residuals at the chosen layer/hook.
        y: ``(n,)`` int target-square labels (the 2-ply-ahead move target).
        z_squares: ``(n,)`` int conditioning-square indices (first-move target).
        seed: optional torch seed for reproducible weight init.

    Returns:
        Trained :class:`BilinearSquarePredictor`.
    """
    Z = conditioning_from_squares(X, z_squares)
    data = ProbeData.create(X=X, y=y, Z=Z).split(val_split=0)
    probe = BilinearSquarePredictor()
    probe.train(
        data,
        n_epochs=n_epochs,
        lr=lr,
        batch_size=batch_size,
        weight_decay=weight_decay,
        k=k,
        device=device,
        seed=seed,
        pbar=pbar,
    )
    return probe


def evaluate_probe(
    probe: BilinearSquarePredictor,
    X: np.ndarray,
    y: np.ndarray,
    z_squares: np.ndarray,
) -> float:
    """Return top-1 target-square accuracy of ``probe`` on held-out data.

    Args:
        probe: trained :class:`BilinearSquarePredictor`.
        X: ``(n, 64, d_model)`` residuals.
        y: ``(n,)`` int target-square labels.
        z_squares: ``(n,)`` int conditioning-square indices.

    Returns:
        Fraction of examples whose argmax predicted square equals ``y``.
    """
    Z = conditioning_from_squares(X, z_squares)
    preds = probe.predict(X, Z)
    return float((preds == np.asarray(y)).mean())


def shuffle_label_control_data(
    y: np.ndarray, *, seed: int = 0
) -> np.ndarray:
    """Return a permuted copy of ``y`` — the shuffled-label control.

    Training on shuffled labels destroys the X<->y relationship while keeping
    the marginal label distribution, so a probe trained on it measures the
    floor a bilinear model can reach by memorising label frequencies / spurious
    structure. The headline is real-probe accuracy MINUS this control (plus the
    random-weights-model control on the GPU side). See KF research-validity
    pitfall "friendly judges ... measure the GAP".

    Args:
        y: ``(n,)`` int labels.
        seed: PRNG seed for the permutation.

    Returns:
        Permuted copy of ``y`` (same shape, same multiset of values).
    """
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(y))
    return np.asarray(y)[perm]
