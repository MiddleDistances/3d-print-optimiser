"""Local comparison policies. Each axis increases with material removed."""

import numpy as np


def _order(ctx, i):
    row = ctx.history[i]
    return not row["feasible"], row["score"], i


def random_search(ctx):
    for i in ctx.rng.permutation(ctx.available())[: ctx.remaining]:
        ctx.evaluate(int(i))


def _walk(ctx, width):
    # Expand the nearest forward shell around each retained design. Start a
    # fresh branch after a local optimum so the same query budget is used.
    parents = [0]
    while ctx.remaining:
        children = []
        for parent in parents:
            if not ctx.remaining:
                break
            ids = ctx.available()
            delta = ctx.points[ids] - ctx.points[parent]
            valid = np.all(delta >= 0, axis=1)
            if not valid.any():
                continue
            dist = delta.sum(axis=1)
            shell = ids[valid & np.isclose(dist, dist[valid].min())]
            for i in ctx.rng.permutation(shell)[: ctx.remaining]:
                ctx.evaluate(int(i))
                children.append(int(i))
        children.sort(key=lambda i: _order(ctx, i))
        if width == 1:
            parents = [
                i for i in children if _order(ctx, i)[:2] < _order(ctx, parents[0])[:2]
            ][:1]
        else:
            parents = children[:width]
        if not parents and ctx.remaining:
            i = int(ctx.rng.choice(ctx.available()))
            ctx.evaluate(i)
            parents = [i]


def greedy(ctx):
    _walk(ctx, 1)


def beam(ctx):
    _walk(ctx, 3)
