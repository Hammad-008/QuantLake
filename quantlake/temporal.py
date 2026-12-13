"""Small CPU temporal convolution network, with trainable kernels and Adam updates."""

import numpy as np


def patches(x, dilation):
    length = x.shape[1] - 2 * dilation
    return np.concatenate(
        [x[:, offset : offset + length] for offset in (0, dilation, 2 * dilation)], axis=2
    )


class TemporalNet:
    """Two valid causal convolutions, temporal average pooling, and a linear forecast head."""

    def __init__(self, channels, context_size, seed=42, width=8):
        self.rng = np.random.default_rng(seed)

        def weights(n, out):
            return self.rng.normal(0, np.sqrt(2 / n), (n, out)).astype("float32")

        self.params = [
            weights(channels * 3, width),
            np.zeros(width, "f"),
            weights(width * 3, width),
            np.zeros(width, "f"),
            weights(width * 2 + context_size, 1),
            np.zeros(1, "f"),
        ]

    def forward(self, x, context):
        w1, b1, w2, b2, head, bias = self.params
        p1 = patches(x, 1)
        h1 = np.maximum(p1 @ w1 + b1, 0)
        p2 = patches(h1, 4)
        h2 = np.maximum(p2 @ w2 + b2, 0)
        half = h2.shape[1] // 2
        joined = np.column_stack((h2[:, :half].mean(axis=1), h2[:, half:].mean(axis=1), context))
        return (joined @ head + bias).ravel(), (p1, h1, p2, h2, joined)

    def gradients(self, cache, residual):
        p1, h1, p2, h2, joined = cache
        w2, head = self.params[2], self.params[4]
        dy = 2 * residual[:, None] / len(residual)
        width, half = h2.shape[2], h2.shape[1] // 2
        pooled = dy @ head.T
        dh2 = np.empty_like(h2)
        dh2[:, :half] = pooled[:, None, :width] / half
        dh2[:, half:] = pooled[:, None, width : 2 * width] / (h2.shape[1] - half)
        dh2 *= h2 > 0
        dp2 = dh2 @ w2.T
        dh1 = np.zeros_like(h1)
        for tap, offset in enumerate((0, 4, 8)):
            dh1[:, offset : offset + dp2.shape[1]] += dp2[:, :, tap * width : (tap + 1) * width]
        dh1 *= h1 > 0

        def kernel_grad(p, dh):
            return p.reshape(-1, p.shape[-1]).T @ dh.reshape(-1, dh.shape[-1])

        return [
            kernel_grad(p1, dh1),
            dh1.sum(axis=(0, 1)),
            kernel_grad(p2, dh2),
            dh2.sum(axis=(0, 1)),
            joined.T @ dy,
            dy.sum(axis=0),
        ]

    def predict(self, x, context):
        return np.concatenate(
            [self.forward(x[i : i + 128], context[i : i + 128])[0] for i in range(0, len(x), 128)]
        )

    def fit(self, x, context, y, train, validation, epochs=16):
        m = [np.zeros_like(p) for p in self.params]
        v = [np.zeros_like(p) for p in self.params]
        step, best_epoch, best_loss = 0, 0, np.inf
        saved = [p.copy() for p in self.params]
        for epoch in range(1, epochs + 1):
            order = self.rng.permutation(np.flatnonzero(train))
            for start in range(0, len(order), 64):
                ix = order[start : start + 64]
                pred, cache = self.forward(x[ix], context[ix])
                grads = self.gradients(cache, pred - y[ix])
                step += 1
                for p, g, a, b in zip(self.params, grads, m, v):
                    a *= 0.9
                    a += 0.1 * g
                    b *= 0.999
                    b += 0.001 * g * g
                    p -= 0.002 * (a / (1 - 0.9**step)) / (np.sqrt(b / (1 - 0.999**step)) + 1e-8)
            loss = np.mean((self.predict(x[validation], context[validation]) - y[validation]) ** 2)
            if loss < best_loss:
                best_loss, best_epoch = loss, epoch
                saved = [p.copy() for p in self.params]
            elif epoch - best_epoch >= 4:
                break
        self.params = saved
        return best_epoch
