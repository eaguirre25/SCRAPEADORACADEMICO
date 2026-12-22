"""Precalcula las posiciones de la red de documentos (docs/data/posiciones/*.json).

Sin estos archivos cada visita tiene que simular la red en su navegador, lo que lleva
decenas de segundos en un teléfono. Se aplican las mismas fuerzas que docs/stellar-network.js
usa como respaldo: un territorio por tema, atracción por enlaces, repulsión y choque.

Criterios del dibujo:
- superficie del territorio de un tema: cantidad de artículos con enlaces;
- separación entre territorios: diferencia entre las palabras clave de los temas (topic_map);
- tamaño de un artículo: cantidad de conexiones;
- posición de un artículo dentro del tema: sus enlaces lo acercan a los artículos conectados.

Lee lo que publican generate_dashboard.py y build_document_layers.py, así que va después de
ambos. Cada archivo lleva una firma de los documentos, sus temas y los enlaces: si no coincide
con lo que carga la página, esta lo ignora y simula. El resultado es determinista.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import time
from pathlib import Path

import numpy as np
from scipy import fft
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
VERSION = 1
GOLDEN = 2.399963229728653
REACH = 220  # alcance de la repulsión
CELL = 14    # lado de la grilla con que se aproxima


def signature(nodes, edges):
    """Misma cuenta que layoutSignature() en docs/stellar-network.js (FNV-1a sobre UTF-16)."""
    text = "\n".join(f"{n['id']}\t{n.get('topic') or ''}" for n in nodes)
    h = 0x811C9DC5
    for unit in np.frombuffer(text.encode("utf-16-le"), dtype="<u2").tolist():
        h = ((h ^ unit) * 0x01000193) & 0xFFFFFFFF
    total = int(((edges[:, 0] + 1) * (edges[:, 1] + 7)).sum()) if len(edges) else 0
    return f"{VERSION}-{h:x}-{len(nodes)}-{len(edges)}-{total}"


def pack(radii):
    """Ubica círculos sin superponerlos, de mayor a menor y lo más cerca posible del centro."""
    placed = np.zeros((0, 3))
    for r in radii:
        if not len(placed):
            spot = (0.0, 0.0)
        elif len(placed) == 1:
            spot = (placed[0, 2] + r, 0.0)
        else:
            options = []
            for i in range(len(placed)):
                a, b = placed[i], placed[i + 1:]
                d = np.hypot(b[:, 0] - a[0], b[:, 1] - a[1])
                ra, rb = a[2] + r, b[:, 2] + r
                ok = (d <= ra + rb) & (d > 0)
                b, d, rb = b[ok], d[ok], rb[ok]
                along = (ra * ra - rb * rb + d * d) / (2 * d)
                height = np.sqrt(np.maximum(0, ra * ra - along * along))
                ux, uy = (b[:, 0] - a[0]) / d, (b[:, 1] - a[1]) / d
                for side in (1, -1):
                    options.append(np.c_[a[0] + ux * along - side * uy * height, a[1] + uy * along + side * ux * height])
            options = np.vstack(options)
            gaps = np.hypot(options[:, None, 0] - placed[None, :, 0], options[:, None, 1] - placed[None, :, 1])
            free = options[(gaps >= placed[None, :, 2] + r - 1e-6).all(axis=1)]
            spot = free[np.argmin(np.round(np.hypot(free[:, 0], free[:, 1]), 6))]
        placed = np.vstack([placed, [spot[0], spot[1], r]])
    centre = np.average(placed[:, :2], axis=0, weights=placed[:, 2] ** 2)
    return placed[:, :2] - centre


def topic_distances(topics, keywords, count):
    """1 − coseno entre los perfiles de palabras clave (ponderadas por IDF) de los temas.

    A cada perfil se le resta el promedio: así cuenta lo que distingue a un tema y no el
    vocabulario que comparte todo el corpus.
    """
    names, rows, cols = {}, [], []
    for i, (topic, words) in enumerate(zip(topics, keywords)):
        if topic >= 0:
            for word in set(words):
                rows.append(topic)
                cols.append(names.setdefault(word, len(names)))
    if not names:
        return np.ones((count, count)) - np.eye(count)
    table = np.zeros((count, len(names)))
    np.add.at(table, (rows, cols), 1)
    documents = max(1, int((topics >= 0).sum()))
    table *= np.log((documents + 1) / (table.sum(axis=0) + 1)) + 1
    table /= np.maximum(np.linalg.norm(table, axis=1, keepdims=True), 1e-9)
    table -= table[table.any(axis=1)].mean(axis=0)
    table /= np.maximum(np.linalg.norm(table, axis=1, keepdims=True), 1e-9)
    return np.clip(1 - table @ table.T, 0, 2) * (1 - np.eye(count))


def topic_map(radii, different):
    """Centros de los territorios: el espacio que separa dos bordes crece con la diferencia entre los temas."""
    n = len(radii)
    if n < 3:
        return pack(radii)
    pairs = ~np.eye(n, dtype=bool)
    ranks = np.zeros((n, n))
    upper = np.triu_indices(n, 1)
    order = np.argsort(np.argsort(different[upper], kind="stable"), kind="stable") / max(1, len(upper[0]) - 1)
    ranks[upper] = order
    ranks += ranks.T
    touching = radii[:, None] + radii[None, :]
    wanted = touching + 5.5 * radii.mean() * ranks ** 1.5
    centre = np.eye(n) - 1 / n
    values, vectors = np.linalg.eigh(-0.5 * centre @ np.where(pairs, wanted, 0) ** 2 @ centre)
    at = vectors[:, -2:] * np.sqrt(np.maximum(values[-2:], 1e-9))
    at *= np.sign(at[np.argmax(np.abs(at), axis=0), [0, 1]])  # signo fijo: el resultado es reproducible
    weight = np.where(pairs, 1 / wanted ** 2, 0)
    inverse = np.linalg.pinv(np.diag(weight.sum(axis=1)) - weight)
    for _ in range(400):  # SMACOF: acerca las distancias dibujadas a las buscadas
        gap = np.hypot(*(at[:, None] - at[None]).transpose(2, 0, 1))
        ratio = np.where(pairs, -weight * wanted / np.maximum(gap, 1e-6), 0)
        np.fill_diagonal(ratio, -ratio.sum(axis=1))
        at = inverse @ ratio @ at
    for _ in range(300):  # aparta los territorios que hayan quedado superpuestos
        delta = at[:, None] - at[None]
        gap = np.maximum(np.hypot(delta[..., 0], delta[..., 1]), 1e-6)
        push = np.where(pairs, np.maximum(0, touching - gap), 0)
        if push.max() < 0.5:
            break
        at = at + (delta / gap[..., None] * (push * 0.5)[..., None]).sum(axis=1) * 0.6
    return at - np.average(at, axis=0, weights=radii ** 2)


def rank_correlation(a, b):
    rank = lambda v: np.argsort(np.argsort(v, kind="stable"), kind="stable").astype(float)
    return float(np.corrcoef(rank(a), rank(b))[0, 1]) if len(a) > 2 else 1.0


def repulsion(x, y, size):
    """Suma de d/|d|² sobre los vecinos a menos de REACH, por convolución en una grilla."""
    half = size * CELL / 2
    gx, gy = np.clip((x + half) / CELL, 0, size - 2), np.clip((y + half) / CELL, 0, size - 2)
    ix, iy = gx.astype(int), gy.astype(int)
    fx, fy = gx - ix, gy - iy
    cells = [((iy + b) * size + ix + a, (fx if a else 1 - fx) * (fy if b else 1 - fy)) for a in (0, 1) for b in (0, 1)]
    mass = np.zeros(size * size)
    for index, share in cells:
        mass += np.bincount(index, share, size * size)
    kx, ky = kernel(size)
    spectrum = fft.rfft2(mass.reshape(size, size), s=(2 * size, 2 * size))
    result = []
    for k in (kx, ky):
        field = fft.irfft2(spectrum * k, s=(2 * size, 2 * size))[:size, :size].ravel()
        result.append(sum(field[index] * share for index, share in cells))
    return result


_kernels = {}


def kernel(size):
    if size not in _kernels:
        offset = fft.fftfreq(2 * size, 1 / (2 * size)) * CELL
        dx, dy = np.meshgrid(offset, offset)
        d2 = dx * dx + dy * dy
        near = (d2 > 0) & (d2 < REACH * REACH)
        weight = np.where(near, 1 / np.maximum(d2, CELL * CELL / 2), 0)
        _kernels[size] = fft.rfft2(dx * weight), fft.rfft2(dy * weight)
    return _kernels[size]


def separate(x, y, radius):
    """Desplazamientos que apartan a los puntos superpuestos; el más grande se mueve menos."""
    pairs = cKDTree(np.c_[x, y]).query_pairs(2 * radius.max(), output_type="ndarray")
    a, b = pairs[:, 0], pairs[:, 1]
    dx, dy = x[a] - x[b], y[a] - y[b]
    d = np.maximum(np.hypot(dx, dy), 1e-3)
    push = radius[a] + radius[b] - d
    hit = push > 0
    a, b, dx, dy, push = a[hit], b[hit], (dx / d)[hit], (dy / d)[hit], push[hit]
    share = radius[b] ** 2 / (radius[a] ** 2 + radius[b] ** 2)
    n = len(x)
    move = lambda u: np.bincount(a, u * push * share, n) - np.bincount(b, u * push * (1 - share), n)
    crowd = np.maximum(1, (np.bincount(a, minlength=n) + np.bincount(b, minlength=n)) / 3)
    return move(dx) / crowd, move(dy) / crowd


def layout(topics, edges, weights, keywords):
    """Posiciones de los documentos con enlaces y centro de cada tema. `topics` usa -1 para «sin tema»."""
    n = len(topics)
    s, t = edges[:, 0], edges[:, 1]
    degree = np.bincount(s, minlength=n) + np.bincount(t, minlength=n)
    radius = 3.6 + (degree / degree.max()) ** 0.72 * 10.5 + 2.2
    sizes = np.bincount(topics[topics >= 0]) if (topics >= 0).any() else np.zeros(0, int)
    present = np.argsort(-sizes, kind="stable")
    present = present[sizes[present] > 0]
    target = np.zeros((len(sizes) + 1, 2))  # la última fila es el centro, para «sin tema»
    if len(present):
        radii = 26 + 13 * np.sqrt(sizes[present])
        different = topic_distances(topics, keywords, len(sizes))[np.ix_(present, present)]
        target[present] = topic_map(radii, different)
    hx, hy = target[topics, 0], target[topics, 1]
    pull = np.where(topics >= 0, 0.2, 0.035)
    i = np.arange(n)
    start = np.where(topics >= 0, 18 + (i % 17) * 2.5, 190 + (i % 45) * 4)
    x, y = hx + np.cos(i * GOLDEN) * start, hy + np.sin(i * GOLDEN) * start
    vx, vy = np.zeros(n), np.zeros(n)
    rest = 60 - 30 * weights
    strength = np.where((topics[s] == topics[t]) & (topics[s] >= 0), 0.05 + 0.1 * weights, 0.006)
    bias = degree[s] / (degree[s] + degree[t])
    # Todos los enlaces tiran a la vez: se limita la suma por documento para que no oscile.
    stiff = np.maximum(1, (np.bincount(s, strength * (1 - bias), n) + np.bincount(t, strength * bias, n)) / 0.6)
    alpha = 1.0
    while alpha > 0.001:
        alpha *= 0.93
        dx, dy = x[t] + vx[t] - x[s] - vx[s], y[t] + vy[t] - y[s] - vy[s]
        d = np.maximum(np.hypot(dx, dy), 1e-6)
        f = (d - rest) / d * alpha * strength
        for v, delta in ((vx, dx * f), (vy, dy * f)):
            v += (np.bincount(s, delta * (1 - bias), n) - np.bincount(t, delta * bias, n)) / stiff
        extent = max(np.abs(x).max(), np.abs(y).max()) + 2 * CELL
        rx, ry = repulsion(x, y, fft.next_fast_len(math.ceil(2 * extent / CELL), real=True))
        vx += 34 * alpha * rx + (hx - x) * pull * alpha
        vy += 34 * alpha * ry + (hy - y) * pull * alpha
        cx, cy = separate(x + vx, y + vy, radius)
        vx, vy = (vx + cx) * 0.6, (vy + cy) * 0.6
        x, y = x + vx, y + vy
    for _ in range(30):
        cx, cy = separate(x, y, radius)
        x, y = x + cx, y + cy
    centres, fidelity = {}, None
    if len(present):
        for topic in present:
            inside = topics == topic
            centres[int(topic)] = (float(np.median(x[inside])), float(np.median(y[inside])))
        at = np.array([centres[int(t)] for t in present])
        upper = np.triu_indices(len(present), 1)
        gap = np.hypot(*(at[upper[0]] - at[upper[1]]).T) - radii[upper[0]] - radii[upper[1]]
        fidelity = rank_correlation(gap, different[upper])
    return np.c_[x, y], centres, fidelity


def encode(points, sign):
    scale = max(float(np.abs(points).max()), 1.0) / 32000
    packed = np.round(points / scale).astype("<i2").tobytes()
    return {"firma": sign, "escala": round(scale, 8), "xy": base64.b64encode(packed).decode("ascii")}


def read_layers(folder):
    """Archivos de enlaces publicados: {clave: arreglo [origen, destino, peso]}."""
    files = {"keywords-" + f.stem.removeprefix("keyword-edges-"): f for f in sorted(folder.glob("keyword-edges-*.json"))}
    manifest = folder / "layers-manifest.json"
    if manifest.exists():
        for layer in json.loads(manifest.read_text(encoding="utf-8")).get("layers", []):
            files[layer["id"]] = folder / Path(layer["file"]).name
    layers = {}
    for key, file in files.items():
        if file.exists():
            rows = [row[:3] for row in json.loads(file.read_text(encoding="utf-8"))]
            if rows:
                layers[key] = np.array(rows, dtype=float)
    return layers


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=ROOT / "docs/data")
    args = p.parse_args(argv)
    out = args.data / "posiciones"
    out.mkdir(parents=True, exist_ok=True)
    layers, written, began = read_layers(args.data), set(), time.time()
    papers = json.loads((args.data / "papers.json").read_text(encoding="utf-8")) if (args.data / "papers.json").exists() else {}
    for network in sorted(args.data.glob("network-*.json")):
        nodes = json.loads(network.read_text(encoding="utf-8"))
        names = {name: k for k, name in enumerate(sorted({n["topic"] for n in nodes if n.get("topic")}))}
        topics = np.array([names.get(n.get("topic"), -1) for n in nodes])
        words = [papers.get(n["id"], {}).get("keywords") or [] for n in nodes]
        by_number = {k: name for name, k in names.items()}
        for key, rows in layers.items():
            edges = rows[:, :2].astype(np.int64)
            linked = np.unique(edges)
            weights = rows[:, 2] / max(1.0, rows[:, 2].max())
            points, centres, fidelity = layout(topics[linked], np.searchsorted(linked, edges), weights, [words[i] for i in linked])
            path = out / f"{network.stem.removeprefix('network-')}--{key}.json"
            path.write_text(json.dumps({
                **encode(points, signature(nodes, edges)),
                "temas": {by_number[t]: [round(a, 1), round(b, 1)] for t, (a, b) in centres.items()},
                # Correlación de rangos entre la separación dibujada y la diferencia de palabras clave.
                "fidelidad": None if fidelity is None else round(fidelity, 3),
            }, separators=(",", ":")), encoding="utf-8")
            written.add(path)
    for old in set(out.glob("*.json")) - written:
        old.unlink()  # de un modelo o una capa que ya no se publica
    print(f"Posiciones: {len(written)} archivos, {sum(f.stat().st_size for f in written) / 1e6:.1f} MB, {time.time() - began:.0f} s")


if __name__ == "__main__":
    main()
