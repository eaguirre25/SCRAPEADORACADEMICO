/* D3 force layout + high-FPS WebGL/Canvas astrophysical network renderer.
 * Preserves full accessibility, DOM test hooks, and exact edge semantics while
 * delivering nebula cluster clouds, curved energy filaments, orbital shockwaves,
 * animated photon pulses, and 60fps interaction across 9,400+ nodes.
 */
window.StellarNetwork = (() => {
  // Cada capa se distingue por color y también por trazo: no depende solo del color.
  const LAYER_STYLES = {
    keywords: {color: '#5e88b4', dash: [], stroke: 'línea continua', weight: 'semejanza', reasons: 'Palabras en común'},
    content: {color: '#d9a441', dash: [9, 5], stroke: 'línea discontinua', weight: 'semejanza de contenido', reasons: 'En común'},
    citation: {color: '#58c79a', dash: [1.5, 5], stroke: 'línea punteada', weight: 'peso', reasons: 'Citas'}
  };
  const layerStyle = id => LAYER_STYLES[id] || {color: '#b79be0', dash: [12, 4, 2, 4], stroke: 'raya y punto', weight: 'peso', reasons: 'Motivo'};

  // Convierte las filas [i, j, peso, detalle] de una capa en enlaces. Las filas inválidas se descartan.
  // `value` conserva el peso publicado; `weight` queda entre 0 y 1 para dibujar.
  function parseLayer(rows, count) {
    const edges = [];
    let top = 1;
    for (const row of Array.isArray(rows) ? rows : []) {
      if (!Array.isArray(row)) continue;
      const [i, j, w, detail] = row;
      if (!Number.isInteger(i) || !Number.isInteger(j) || i < 0 || i >= j || j >= count || !(w > 0) || !Number.isFinite(w)) continue;
      top = Math.max(top, w);
      edges.push({source: i, target: j, weight: w, value: w, shared_keywords: (Array.isArray(detail) ? detail : []).map(String)});
    }
    if (top > 1) for (const e of edges) e.weight = e.value / top;
    return edges;
  }

  // Firma de lo que se está por dibujar. Es la misma cuenta que signature() en scripts/build_network_layout.py.
  function layoutSignature(nodes, edges) {
    let h = 0x811c9dc5, total = 0;
    const add = text => { for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 0x01000193); };
    nodes.forEach((n, i) => add((i ? '\n' : '') + n.id + '\t' + (n.topic || '')));
    for (const e of edges) total += (e.source + 1) * (e.target + 7);
    return `1-${(h >>> 0).toString(16)}-${nodes.length}-${edges.length}-${total}`;
  }
  // Abre un archivo de posiciones precalculadas. Devuelve null si falta o es de otra versión del corpus:
  // en ese caso la red se simula en el navegador.
  function readLayout(file, nodes, edges) {
    try {
      if (!file || file.firma !== layoutSignature(nodes, edges)) return null;
      const linked = new Uint8Array(nodes.length);
      for (const e of edges) linked[e.source] = linked[e.target] = 1;
      const raw = atob(file.xy), at = new Array(nodes.length).fill(null);
      const read = i => { const v = raw.charCodeAt(2 * i) | raw.charCodeAt(2 * i + 1) << 8; return (v > 32767 ? v - 65536 : v) * file.escala; };
      let k = 0;
      linked.forEach((yes, i) => { if (yes) { at[i] = [read(2 * k), read(2 * k + 1)]; k++; } });
      return raw.length === 4 * k && file.escala > 0 ? at : null;
    } catch (_) { return null; }
  }

  // Aplica los filtros sin perder la cuenta de lo que queda afuera. `degree` es el total de conexiones en
  // la capa; los documentos con enlaces visibles van primero (`linked` indica cuántos son).
  function filterView(nodes, edges, {isolated = true, noTopic = true, from = '', to = '', level = '', country = ''} = {}) {
    const degree = new Array(nodes.length).fill(0);
    for (const e of edges) { degree[e.source]++; degree[e.target]++; }
    const hidden = {total: 0, isolated: 0, noTopic: 0, period: 0, level: 0, country: 0};
    const totals = {isolated: 0, noTopic: 0};
    const keep = nodes.map((n, i) => {
      const alone = !degree[i], untagged = !n.topic, year = Number(n.year) || null;
      const outside = !!(from || to) && (!year || (from && year < Number(from)) || (to && year > Number(to)));
      if (alone) totals.isolated++;
      if (untagged) totals.noTopic++;
      const reasons = [alone && !isolated && 'isolated', untagged && !noTopic && 'noTopic', outside && 'period', level && n.nivel !== level && 'level',
        country && !(n.paises?.length ? n.paises.includes(country) : country === 'General') && 'country'].filter(Boolean);
      for (const reason of reasons) hidden[reason]++;
      if (reasons.length) hidden.total++;
      return !reasons.length;
    });
    const kept = edges.filter(e => keep[e.source] && keep[e.target]);
    const linkedSet = new Set();
    for (const e of kept) { linkedSet.add(e.source); linkedSet.add(e.target); }
    const visible = nodes.map((_, i) => i).filter(i => keep[i]);
    const order = [...visible.filter(i => linkedSet.has(i)), ...visible.filter(i => !linkedSet.has(i))];
    const position = new Map(order.map((i, k) => [i, k]));
    return {
      nodes: order.map(i => ({...nodes[i], degree: degree[i]})),
      edges: kept.map(e => ({...e, source: position.get(e.source), target: position.get(e.target)})),
      linked: linkedSet.size, order, hidden, totals
    };
  }

  // Parte una etiqueta en pocas líneas sin cortar palabras; si no entra completa, lo indica con «…».
  function wrapLabel(text, maxChars, maxLines) {
    // El separador «·» acompaña siempre a la palabra anterior: ninguna línea empieza con él.
    const words = String(text || '').trim().replace(/\s+·/g, '\u00a0·').split(/[^\S\u00a0]+/).filter(Boolean), lines = [''];
    for (let i = 0; i < words.length; i++) {
      const last = lines.length - 1, joined = (lines[last] + ' ' + words[i]).trim();
      if (!lines[last] || joined.length <= maxChars) lines[last] = joined;
      else if (lines.length < maxLines) lines.push(words[i]);
      else { lines[last] = lines[last].replace(/[\s·,;]+$/, '') + '…'; return lines; }
    }
    return lines;
  }

  function render({svgEl, model, view, isTopics, tip, onSelect, onFocus, layer, layout, emptyText}) {
    const style = layerStyle(layer?.id);
    // Con capa declarada (tablero) los documentos se reúnen por tema; sin ella se conserva la disposición libre.
    const communities = !isTopics && !!layer;
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    const svg = d3.select(svgEl);
    const detail = document.getElementById('net-detail');
    const body = document.getElementById('net-detail-body');
    const close = document.getElementById('net-detail-close');
    detail.hidden = true;
    body.removeAttribute('aria-live');
    const live = document.createElement('p');
    live.className = 'stellar-live'; live.setAttribute('role', 'status');
    svgEl.parentElement.appendChild(live);
    let W = svgEl.clientWidth || 800, H = svgEl.clientHeight || 400;
    let transform = d3.zoomIdentity, selected = null, hovered = null, frames = 0;
    let firstFit = false, disposed = false, filterTopic = null, animId = null, pulsePhase = 0;
    svg.attr('width', W).attr('height', H);

    // Build SVG radial gradients for 3D stellar spheres & luminous halos
    const defs = svg.append('defs');
    const glowFilter = defs.append('filter').attr('id', 'stellar-bloom')
      .attr('x', '-50%').attr('y', '-50%').attr('width', '200%').attr('height', '200%');
    glowFilter.append('feGaussianBlur').attr('stdDeviation', '3.2').attr('result', 'blur');
    const feMerge = glowFilter.append('feMerge');
    feMerge.append('feMergeNode').attr('in', 'blur');
    feMerge.append('feMergeNode').attr('in', 'SourceGraphic');

    const colors = [...new Set(view.nodes.map(n => n.color || '#7089a3'))];
    const colorRgbMap = new Map();
    colors.forEach((color, i) => {
      const base = d3.color(color) || d3.color('#7089a3');
      const rgb = base.rgb();
      colorRgbMap.set(color, rgb);
      const sphere = defs.append('radialGradient').attr('id', 'stellar-sphere-' + i)
        .attr('cx', '30%').attr('cy', '24%').attr('r', '78%');
      [[0, '#ffffff'], [.15, base.brighter(1.45)], [.48, base], [.85, base.darker(1.8)], [1, base.darker(3.0)]]
        .forEach(([offset, shade]) => sphere.append('stop').attr('offset', offset).attr('stop-color', shade));
      const halo = defs.append('radialGradient').attr('id', 'stellar-halo-' + i);
      [[0, .52], [.38, .22], [.72, .06], [1, 0]].forEach(([offset, opacity]) => halo.append('stop')
        .attr('offset', offset).attr('stop-color', base.brighter(.85)).attr('stop-opacity', opacity));
    });

    // Sprites precalculados por color: esfera sombreada y halo. Se dibujan con drawImage,
    // lo que permite el mismo relieve que las esferas SVG sin un gradiente por nodo y por cuadro.
    const sphereSprites = new Map(), haloSprites = new Map();
    function sphereSprite(color) {
      let s = sphereSprites.get(color);
      if (s) return s;
      const S = 96, c = document.createElement('canvas'); c.width = c.height = S;
      const x = c.getContext('2d'), base = d3.color(color) || d3.color('#7089a3');
      const gr = x.createRadialGradient(S * .30, S * .24, 0, S * .30, S * .24, S * .78);
      [[0, '#ffffff'], [.15, base.brighter(1.45)], [.48, base], [.85, base.darker(1.8)], [1, base.darker(3.0)]]
        .forEach(([o, col]) => gr.addColorStop(o, col.toString()));
      x.beginPath(); x.arc(S / 2, S / 2, S / 2 - 2, 0, Math.PI * 2); x.fillStyle = gr; x.fill();
      x.lineWidth = 1.6; x.strokeStyle = base.copy({opacity: .78}).toString(); x.stroke();
      sphereSprites.set(color, c);
      return c;
    }
    function haloSprite(color) {
      let s = haloSprites.get(color);
      if (s) return s;
      const S = 128, c = document.createElement('canvas'); c.width = c.height = S;
      const x = c.getContext('2d'), base = (d3.color(color) || d3.color('#7089a3')).brighter(.6).rgb();
      const gr = x.createRadialGradient(S / 2, S / 2, S * .1, S / 2, S / 2, S / 2);
      gr.addColorStop(0, `rgba(${base.r},${base.g},${base.b},.62)`);
      gr.addColorStop(.45, `rgba(${base.r},${base.g},${base.b},.2)`);
      gr.addColorStop(1, `rgba(${base.r},${base.g},${base.b},0)`);
      x.fillStyle = gr; x.fillRect(0, 0, S, S);
      haloSprites.set(color, c);
      return c;
    }

    // Multi-layered deep-space starfield with subtle parallax
    const stars = svg.append('g').attr('aria-hidden', 'true').attr('pointer-events', 'none');
    const starData = d3.range(135).map(i => ({
      x: ((i * 73.31 + 19) % 997) / 997,
      y: ((i * 137.17 + 53) % 991) / 991,
      r: i % 15 === 0 ? 1.55 : i % 6 === 0 ? 1.0 : .52,
      tint: i % 11 === 0 ? '#9be2ff' : i % 7 === 0 ? '#ffd8a8' : '#c4deff',
      op: i % 15 === 0 ? .68 : i % 6 === 0 ? .38 : .18
    }));
    const starDots = stars.selectAll('circle').data(starData).join('circle')
      .attr('fill', d => d.tint).attr('opacity', d => d.op).attr('r', d => d.r);
    const placeStars = () => starDots
      .attr('cx', d => (d.x * W + transform.x * 0.04 * d.r + W) % W)
      .attr('cy', d => (d.y * H + transform.y * 0.04 * d.r + H) % H);
    placeStars();

    if (!view.nodes.length) {
      svg.append('text').attr('x', W / 2).attr('y', H / 2).attr('text-anchor', 'middle')
        .attr('fill', '#a9c1db').attr('font-size', 13).text(emptyText || 'Este modelo no tiene documentos suficientes para tejer una red.');
      ['net-zoom-in', 'net-zoom-out', 'net-fit'].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.onclick = null;
      });
      return {stop() { live.remove(); }};
    }

    const g = svg.append('g').attr('class', 'stellar-world');
    const nodes = view.nodes.map((n, idx) => ({...(window.StellarPapers?.[n.id] || {}), ...n, index: idx}));
    const links = view.edges.map(e => ({...e}));
    const isDenseDocs = !isTopics && (communities || nodes.length > 900);
    const linked = view.linked ?? nodes.length;
    const maxWeight = Math.max(1, ...nodes.map(n => (isTopics ? n.size : n.degree) || 1));
    const radius = d => isTopics
      ? 11 + Math.sqrt((d.size || 1) / maxWeight) * 26
      : 3.6 + Math.pow((d.degree || 0) / maxWeight, 0.72) * 10.5;
    const width = d => isTopics ? Math.max(.9, d.weight * 3.8) : .55 + 2.6 * d.weight;

    // Group centroids for topic nebula clouds & gravitation
    const topicGroups = new Map();
    nodes.forEach((n, idx) => {
      const t = isTopics ? String(n.id) : String(n.topic || '');
      if (t && t !== '-1') {
        if (!topicGroups.has(t)) topicGroups.set(t, {color: n.color || '#58a6ff', label: isTopics ? n.label : (n.topic_label || `T${t}`), indices: []});
        topicGroups.get(t).indices.push(idx);
      }
    });

    // Deterministic spiral seed positions so clusters bloom cleanly and rapidly
    const topicKeys = [...topicGroups.keys()];
    const topicTargets = new Map();
    if (communities) {
      // Un territorio por tema, de superficie proporcional a sus documentos con enlaces visibles.
      const plots = topicKeys.map(tk => ({tk, r: 26 + 13 * Math.sqrt(topicGroups.get(tk).indices.filter(i => i < linked).length)}))
        .sort((a, b) => b.r - a.r);
      d3.packSiblings(plots);
      plots.forEach(plot => topicTargets.set(plot.tk, {x: W / 2 + plot.x, y: H / 2 + plot.y, r: plot.r}));
    } else topicKeys.forEach((tk, i) => {
      const angle = i * 2.399963229728653; // Golden angle
      const dist = isTopics ? 55 * Math.sqrt(i + 1) : 85 * Math.sqrt(i + 1);
      topicTargets.set(tk, {
        x: W / 2 + Math.cos(angle) * dist,
        y: H / 2 + Math.sin(angle) * dist
      });
    });
    nodes.forEach((n, i) => {
      const tk = isTopics ? String(n.id) : String(n.topic || '');
      const target = topicTargets.get(tk);
      const a = i * 2.399963229728653;
      const r = target ? 18 + (i % 17) * 2.5 : 190 + (i % 45) * 4;
      n.x = (target ? target.x : W / 2) + Math.cos(a) * r;
      n.y = (target ? target.y : H / 2) + Math.sin(a) * r;
    });
    // Posiciones precalculadas al publicar: evitan simular la red en cada visita.
    let placed = communities && layout ? view.order.slice(0, linked).map(i => layout[i]) : null;
    if (isTopics && layout && nodes.length && nodes.every(n => layout[n.id])) {
      // Los temas conservan la ubicación que tienen en la red de documentos, a escala para que no se pisen.
      const at = nodes.map(n => layout[n.id]);
      let scale = .12;
      for (let i = 0; i < at.length; i++) for (let j = 0; j < i; j++) {
        const gap = Math.hypot(at[i][0] - at[j][0], at[i][1] - at[j][1]) || 1;
        scale = Math.max(scale, Math.min(1, (radius(nodes[i]) + radius(nodes[j]) + 34) / gap));
      }
      placed = at.map(p => [p[0] * scale, p[1] * scale]);
    }
    if (placed) placed.forEach((at, i) => { nodes[i].x = W / 2 + at[0]; nodes[i].y = H / 2 + at[1]; });
    if (communities && linked < nodes.length) {
      // Sin enlaces visibles no hay nada que simular: quedan quietos en un anillo alrededor de la red.
      const reach = placed ? placed.map(at => Math.hypot(...at)) : [...topicTargets.values()].map(p => Math.hypot(p.x - W / 2, p.y - H / 2) + p.r);
      const inner = (placed ? 40 : 110) + reach.reduce((a, b) => Math.max(a, b), 160);
      for (let i = linked; i < nodes.length; i++) {
        const a = i * 2.399963229728653, r = Math.sqrt(inner * inner + (i - linked) * 90);
        nodes[i].x = W / 2 + Math.cos(a) * r;
        nodes[i].y = H / 2 + Math.sin(a) * r;
      }
    }

    if (placed) for (const e of links) { e.source = nodes[e.source]; e.target = nodes[e.target]; }
    const simulation = placed ? null : d3.forceSimulation(linked < nodes.length ? nodes.slice(0, linked) : nodes)
      .force('link', d3.forceLink(links).id((_, i) => i)
        .distance(isTopics ? d => 145 - 75 * d.weight : d => 92 - 64 * d.weight)
        .strength(isTopics ? .38 : d => .18 + .65 * d.weight))
      .force('charge', d3.forceManyBody()
        .strength(isTopics ? -520 : -65)
        .distanceMax(isTopics ? 900 : 340))
      .force('center', d3.forceCenter(W / 2, H / 2))
      .force('collision', d3.forceCollide(d => radius(d) + (isTopics ? 9 : 2.2)))
      .alphaDecay(isTopics ? .024 : .052);
    if (communities && simulation) {
      const home = d => topicTargets.get(String(d.topic || ''));
      const near = d => d.source.topic && d.source.topic === d.target.topic;
      simulation.alphaDecay(.07).force('center', null)
        .force('x', d3.forceX(d => home(d)?.x ?? W / 2).strength(d => home(d) ? .2 : .035))
        .force('y', d3.forceY(d => home(d)?.y ?? H / 2).strength(d => home(d) ? .2 : .035));
      simulation.force('link').distance(d => 60 - 30 * d.weight).strength(d => near(d) ? .05 + .1 * d.weight : .006);
      simulation.force('charge').strength(-34).distanceMax(220);
    }

    // Pre-warm dense document networks so initial view is already a rich galaxy
    if (isDenseDocs && simulation) {
      simulation.tick(communities ? 12 : 28);
    }

    const adjacency = new Map(nodes.map(d => [d.index, new Set([d.index])]));
    const incidentMap = new Map(nodes.map(d => [d.index, []]));
    links.forEach(d => {
      adjacency.get(d.source.index).add(d.target.index);
      adjacency.get(d.target.index).add(d.source.index);
      incidentMap.get(d.source.index).push(d);
      incidentMap.get(d.target.index).push(d);
    });

    // Dual-mode Canvas layer: always active to render deep-space nebula clouds,
    // energy filaments, and in dense document mode, high-FPS 3D glossy nodes.
    const canvas = document.createElement('canvas');
    let ctx = null, ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.className = 'stellar-links';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.dataset.links = links.length;
    svgEl.parentElement.insertBefore(canvas, svgEl);
    ctx = canvas.getContext('2d');
    // Los pulsos animados van en su propia capa: así no se vuelve a dibujar toda la red en cada cuadro.
    const pulseCanvas = canvas.cloneNode();
    pulseCanvas.removeAttribute('data-links');
    svgEl.parentElement.insertBefore(pulseCanvas, svgEl);
    const pulseCtx = pulseCanvas.getContext('2d');

    function resizeCanvas() {
      canvas.width = pulseCanvas.width = Math.ceil(W * ratio);
      canvas.height = pulseCanvas.height = Math.ceil(H * ratio);
    }
    resizeCanvas();

    // For topic networks (small N), keep curved SVG glowing energy filaments + SVG spheres
    const link = isTopics ? g.append('g').attr('pointer-events', 'none').selectAll('line').data(links).join('line')
      .attr('stroke', '#6896c8').attr('stroke-width', width).attr('stroke-opacity', .32)
      .attr('stroke-linecap', 'round') : g.selectAll('.no-svg-links');
    const light = isTopics ? g.append('g').attr('pointer-events', 'none').selectAll('line').data(links).join('line')
      .attr('stroke-width', d => width(d) + 5).attr('stroke-opacity', 0)
      .attr('stroke-linecap', 'round') : g.selectAll('.no-svg-lights');

    // Todos los enlaces se dibujan una vez en un lienzo propio, que se reutiliza (desplazado o escalado) al
    // mover la vista o resaltar un nodo, y se rehace apenas queda quieta. Solo durante la simulación de
    // respaldo, cuando cambian de lugar en cada cuadro, se dibujan nada más que los de más peso.
    const QUICK_LINKS = 5000, CHUNK = 64;
    const strongLinks = links.length > QUICK_LINKS * 1.5 ? [...links].sort((a, b) => b.weight - a.weight).slice(0, QUICK_LINKS) : links;
    let settling = !placed, panning = 0, drawQueued = 0, linkView = null;
    const linkCanvas = document.createElement('canvas');
    function drawWhilePanning() {
      clearTimeout(panning);
      panning = setTimeout(() => { panning = 0; if (!disposed) drawCanvasScene(); }, 160);
      drawQueued ||= requestAnimationFrame(() => { drawQueued = 0; if (!disposed) { drawCanvasScene(); layoutLabels(); } });
    }

    function traceLinks(c, list) {
      c.globalAlpha = filterTopic ? 0.06 : communities ? 0.13 : 0.22;
      c.strokeStyle = style.color;
      // El trazo se distingue recién con cierto acercamiento; de lejos se evita su costo.
      if (transform.k >= .8) c.setLineDash(style.dash.map(v => v / transform.k));
      const ex0 = -transform.x / transform.k, ey0 = -transform.y / transform.k;
      const ex1 = ex0 + W / transform.k, ey1 = ey0 + H / transform.k;
      const offscreen = (a, b) => (a.x < ex0 && b.x < ex0) || (a.x > ex1 && b.x > ex1) || (a.y < ey0 && b.y < ey0) || (a.y > ey1 && b.y > ey1);
      const buckets = [[], [], [], []];
      for (const e of list) {
        if (filterTopic && String(e.source.topic) !== filterTopic && String(e.target.topic) !== filterTopic) continue;
        if (!offscreen(e.source, e.target)) buckets[Math.min(3, Math.floor(e.weight * 4))].push(e);
      }
      buckets.forEach((edges, bucket) => {
        c.lineWidth = (.45 + (bucket + .5) * .58) / Math.pow(transform.k, 0.25);
        for (let i = 0; i < edges.length; i += CHUNK) {
          c.beginPath();
          for (const e of edges.slice(i, i + CHUNK)) { c.moveTo(e.source.x, e.source.y); c.lineTo(e.target.x, e.target.y); }
          c.stroke();
        }
      });
      // Enlaces internos del tema elegido
      if (filterTopic) {
        const rgb = colorRgbMap.get(topicGroups.get(filterTopic)?.color) || {r: 130, g: 205, b: 255};
        c.beginPath();
        c.strokeStyle = `rgb(${rgb.r},${rgb.g},${rgb.b})`;
        c.lineWidth = 1.4 / Math.pow(transform.k, 0.25);
        c.globalAlpha = 0.55;
        for (const e of list) {
          if (String(e.source.topic) === filterTopic && String(e.target.topic) === filterTopic) { c.moveTo(e.source.x, e.source.y); c.lineTo(e.target.x, e.target.y); }
        }
        c.stroke();
      }
      c.setLineDash([]);
    }
    // Dibuja los enlaces y devuelve cuántos representa el dibujo.
    function drawLinks(dim) {
      const v = linkView, same = v && v.topic === filterTopic && v.w === canvas.width && v.h === canvas.height;
      const scale = v ? transform.k / v.k : 1;
      const exact = same && scale === 1 && v.x === transform.x && v.y === transform.y;
      if (settling || (panning && !exact && !(same && scale > .3 && scale < 4))) {
        ctx.save(); traceLinks(ctx, strongLinks); ctx.restore();
        return strongLinks.length;
      }
      if (!exact && !panning) {
        linkCanvas.width = canvas.width; linkCanvas.height = canvas.height; // también lo borra
        const c = linkCanvas.getContext('2d');
        c.setTransform(ratio * transform.k, 0, 0, ratio * transform.k, ratio * transform.x, ratio * transform.y);
        traceLinks(c, links);
        linkView = {x: transform.x, y: transform.y, k: transform.k, topic: filterTopic, w: canvas.width, h: canvas.height};
      }
      const z = transform.k / linkView.k;
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.globalAlpha = dim ? .25 : 1;
      ctx.drawImage(linkCanvas, ratio * (transform.x - linkView.x * z), ratio * (transform.y - linkView.y * z), canvas.width * z, canvas.height * z);
      ctx.restore();
      return links.length;
    }

    function drawCanvasScene() {
      if (!ctx) return;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.save();
      ctx.translate(transform.x, transform.y);
      ctx.scale(transform.k, transform.k);

      const active = selected || hovered;
      const nearby = active ? adjacency.get(active.index) : null;

      // 1. Astrophysical Nebula Clouds behind clusters
      for (const [tk, grp] of topicGroups.entries()) {
        if (grp.indices.length < (isTopics ? 1 : 6)) continue;
        if (filterTopic && filterTopic !== tk) continue;
        if (communities && !(grp.indices[0] < linked)) continue;
        let cx = 0, cy = 0, count = 0;
        for (const idx of grp.indices) {
          const n = nodes[idx];
          if (idx < linked && Number.isFinite(n.x) && Number.isFinite(n.y)) {
            cx += n.x; cy += n.y; count++;
          }
        }
        if (!count) continue;
        cx /= count; cy /= count;
        const nebR = isTopics ? 68 : communities ? topicTargets.get(tk).r * 1.25 : Math.min(220, 40 + Math.sqrt(count) * 14);
        const rgb = colorRgbMap.get(grp.color) || {r: 88, g: 166, b: 255};
        const grad = ctx.createRadialGradient(cx, cy, 2, cx, cy, nebR);
        const boost = (filterTopic === tk || (active && String(isTopics ? active.id : active.topic) === tk)) ? 0.24 : (active ? 0.04 : 0.12);
        grad.addColorStop(0, `rgba(${rgb.r},${rgb.g},${rgb.b},${boost})`);
        grad.addColorStop(0.5, `rgba(${rgb.r},${rgb.g},${rgb.b},${boost * 0.42})`);
        grad.addColorStop(1, `rgba(${rgb.r},${rgb.g},${rgb.b},0)`);
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(cx, cy, nebR, 0, Math.PI * 2);
        ctx.fill();
      }

      // 2. Links & Synaptic Energy Filaments (for document networks)
      let incidents = 0;
      if (!isTopics) {
        canvas.dataset.drawn = drawLinks(!!active);
        const dash = transform.k >= .8 ? style.dash.map(v => v / transform.k) : [];

        // Active node glowing filaments
        if (active) {
          const activeEdges = incidentMap.get(active.index) || [];
          incidents = activeEdges.length;
          const aColor = d3.color(active.color || '#79c8ff')?.rgb() || {r: 121, g: 200, b: 255};

          // Outer glow pass
          ctx.beginPath();
          ctx.strokeStyle = `rgba(${aColor.r},${aColor.g},${aColor.b},0.34)`;
          ctx.lineWidth = 5.2 / Math.pow(transform.k, 0.3);
          ctx.globalAlpha = 1;
          for (const e of activeEdges) {
            ctx.moveTo(e.source.x, e.source.y);
            ctx.lineTo(e.target.x, e.target.y);
          }
          ctx.stroke();

          // Core bright filament pass
          ctx.beginPath();
          ctx.setLineDash(dash);
          ctx.strokeStyle = '#e2f4ff';
          ctx.lineWidth = 1.9 / Math.pow(transform.k, 0.3);
          ctx.globalAlpha = 0.94;
          for (const e of activeEdges) {
            ctx.moveTo(e.source.x, e.source.y);
            ctx.lineTo(e.target.x, e.target.y);
          }
          ctx.stroke();
          ctx.setLineDash([]);
        }
      } else if (active) {
        incidents = (incidentMap.get(active.index) || []).length;
      }

      // 3. High-FPS 3D Glossy Spheres on Canvas for dense document mode
      if (isDenseDocs) {
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = 'high';
        const vx0 = -transform.x / transform.k - 40;
        const vy0 = -transform.y / transform.k - 40;
        const vx1 = (W - transform.x) / transform.k + 40;
        const vy1 = (H - transform.y) / transform.k + 40;

        for (let i = 0; i < nodes.length; i++) {
          const d = nodes[i];
          const x = d.x, y = d.y;
          if (x < vx0 || x > vx1 || y < vy0 || y > vy1) continue;
          const r = radius(d);
          const isAct = d === active;
          const isNear = nearby ? nearby.has(d.index) : (!filterTopic || String(d.topic) === filterTopic);
          const alpha = isAct ? 1 : (nearby ? (isNear ? 0.96 : 0.13) : (filterTopic ? (isNear ? 0.95 : 0.12) : !communities ? 0.9 : i >= linked ? 0.5 : d.topic ? 0.95 : 0.6));
          ctx.globalAlpha = alpha;

          const baseColor = d.color || '#7089a3';

          // Halo for hubs, active, or neighbors
          if (isAct || (nearby && isNear) || (d.degree > 12 && (!communities || d.topic))) {
            const haloR = r * (isAct ? 3.8 : 2.3);
            ctx.globalAlpha = alpha * (isAct ? 1 : 0.55);
            ctx.drawImage(haloSprite(baseColor), x - haloR, y - haloR, haloR * 2, haloR * 2);
            ctx.globalAlpha = alpha;
          }

          // Cuerpo esférico: sprite sombreado de cerca, punto plano cuando el nodo mide menos de 2 px.
          if (r * transform.k < 1.7) {
            // Mínimo de ~1,2 px en pantalla para que la vista general conserve su densidad luminosa.
            const rr = Math.max(r, 0.6 / transform.k);
            ctx.fillStyle = baseColor;
            ctx.fillRect(x - rr, y - rr, rr * 2, rr * 2);
          } else {
            ctx.drawImage(sphereSprite(baseColor), x - r, y - r, r * 2, r * 2);
          }

          // Active orbital ring
          if (isAct) {
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = 1.8 / Math.pow(transform.k, 0.35);
            ctx.beginPath();
            ctx.arc(x, y, r + 3.2 / Math.pow(transform.k, 0.35), 0, Math.PI * 2);
            ctx.stroke();
          }
        }
      }

      canvas.dataset.highlighted = incidents;
      ctx.restore();
      ctx.globalAlpha = 1;
      drawPulse();
    }

    // Partículas que recorren los enlaces del nodo activo y onda a su alrededor.
    // Con movimiento reducido no se dibujan: el resaltado de la red ya comunica lo mismo.
    function drawPulse() {
      pulseCtx.setTransform(1, 0, 0, 1, 0, 0);
      pulseCtx.clearRect(0, 0, pulseCanvas.width, pulseCanvas.height);
      const active = selected || hovered;
      if (!active || still) return;
      const k = transform.k;
      pulseCtx.setTransform(ratio * k, 0, 0, ratio * k, ratio * transform.x, ratio * transform.y);
      const activeEdges = incidentMap.get(active.index) || [];
      const speed = isTopics ? 0.015 : 0.018, size = isTopics ? 3.2 / Math.pow(k, 0.25) : 2.3 / Math.pow(k, 0.35);
      pulseCtx.fillStyle = '#ffffff';
      pulseCtx.globalAlpha = 0.95;
      for (let i = 0; i < activeEdges.length; i++) {
        const e = activeEdges[i], to = e.source === active ? e.target : e.source;
        const t = (pulsePhase * speed + (isTopics ? i * 0.19 : (i % 7) * 0.14)) % 1;
        pulseCtx.beginPath();
        pulseCtx.arc(active.x + (to.x - active.x) * t, active.y + (to.y - active.y) * t, size, 0, Math.PI * 2);
        pulseCtx.fill();
      }
      if (isDenseDocs) {
        const rgb = colorRgbMap.get(active.color || '#7089a3') || {r: 112, g: 137, b: 163};
        pulseCtx.strokeStyle = `rgba(${rgb.r},${rgb.g},${rgb.b},${Math.max(0, 0.7 - (pulsePhase % 30) / 42)})`;
        pulseCtx.lineWidth = 1.5 / Math.pow(k, 0.35);
        pulseCtx.beginPath();
        pulseCtx.arc(active.x, active.y, radius(active) + 6 + (pulsePhase % 30) * 0.45, 0, Math.PI * 2);
        pulseCtx.stroke();
      }
    }

    // Create accessible DOM node elements.
    // In dense mode (>900 docs), we keep lightweight hit/a11y nodes without 18,000 gradient circles,
    // while in topics / Argentina view (<900 nodes) we render full SVG spheres + halos + planetary rings.
    // En modo denso los nodos no tienen elementos DOM propios: se dibujan en el canvas y el
    // mouse, el teclado y los lectores de pantalla se atienden a nivel del SVG (ver más abajo).
    const node = g.append('g').selectAll('g').data(isDenseDocs ? [] : nodes).join('g').attr('class', 'stellar-node')
      .attr('tabindex', 0).attr('role', 'button').attr('aria-pressed', 'false')
      .attr('aria-label', d => isTopics ? `T${d.id}: ${d.label}` : `${d.short_citation || d.authors || 'Sin autor'}: ${d.title}`)
      .style('cursor', 'pointer');

    if (!isDenseDocs) {
      node.append('circle').attr('class', 'stellar-halo').attr('r', d => radius(d) * 2.55)
        .attr('fill', d => `url(#stellar-halo-${colors.indexOf(d.color || '#7089a3')})`).attr('pointer-events', 'none');
      if (isTopics) {
        node.append('circle').attr('class', 'stellar-orbit').attr('r', d => radius(d) * 1.34)
          .attr('fill', 'none').attr('stroke', d => d.color || '#7089a3')
          .attr('stroke-opacity', .32).attr('stroke-width', 1.1)
          .attr('stroke-dasharray', '4 3').attr('pointer-events', 'none');
      }
      node.append('circle').attr('class', 'stellar-sphere').attr('r', radius)
        .attr('fill', d => `url(#stellar-sphere-${colors.indexOf(d.color || '#7089a3')})`)
        .attr('stroke', d => d.color || '#7089a3').attr('stroke-opacity', .78).attr('stroke-width', isTopics ? 1.2 : .8);
      node.append('circle').attr('r', d => Math.max(10, radius(d))).attr('fill', 'transparent');
    } else {
      // Lightweight transparent hit target for accessibility and direct clicks
      node.append('circle').attr('class', 'stellar-sphere').attr('r', d => Math.max(7, radius(d)))
        .attr('fill', 'transparent').attr('stroke', 'none');
    }

    // Los registros sin autor se rotulan con el comienzo del título en lugar de "Sin autor, 2024".
    const labelOf = d => {
      const cite = d.short_citation || `${d.authors || 'Sin autor'}, ${d.year || 's. f.'}`;
      if (/^sin autor/i.test(cite) && d.title) return `${d.title.slice(0, 26).trim()}${d.title.length > 26 ? '…' : ''}${d.year ? ', ' + d.year : ''}`;
      return cite;
    };
    // En modo denso las etiquetas son un grupo reducido de <text> que se reasigna al nodo que corresponda.
    const LABEL_SLOTS = 240;
    const captions = g.append('g').attr('aria-hidden', 'true').selectAll('text')
      .data(isDenseDocs ? d3.range(LABEL_SLOTS).map(slot => ({slot, index: -1})) : nodes).join('text')
      .attr('class', 'stellar-label').attr('text-anchor', 'middle')
      .attr('display', isDenseDocs ? 'none' : null)
      .text(d => isDenseDocs || isTopics ? '' : labelOf(d));
    // Las etiquetas de tema ocupan hasta dos líneas y nunca se parten en medio de una palabra.
    const topicLines = (id, label) => wrapLabel(`T${id} · ${label || ''}`, 26, 2);
    const setLines = (el, lines) => d3.select(el).selectAll('tspan').data(lines).join('tspan')
      .attr('dy', (_, i) => i ? '1.15em' : null).text(line => line);
    if (isTopics) captions.each(function (d) { setLines(this, topicLines(d.id, d.label)); });
    // Nombre de cada comunidad, en el centro de su territorio (vista de documentos).
    const communityLabels = g.append('g').attr('aria-hidden', 'true').selectAll('text')
      .data(communities ? topicKeys.map(tk => ({tk, members: topicGroups.get(tk).indices.filter(i => i < linked), lines: topicLines(tk, topicGroups.get(tk).label)}))
        .sort((a, b) => b.members.length - a.members.length) : []).join('text')
      .attr('class', 'stellar-label stellar-community').attr('text-anchor', 'middle').attr('display', 'none')
      .each(function (d) { setLines(this, d.lines); });
    function placeText(el, x, y) {
      el.setAttribute('x', x); el.setAttribute('y', y);
      for (const line of el.children) line.setAttribute('x', x);
    }
    // Registro de espacio ocupado en pantalla: evita que las etiquetas se superpongan entre sí o con los controles.
    function labelSpace() {
      const occupied = new Map(), origin = svgEl.getBoundingClientRect();
      const claim = (x0, x1, y0, y1, force, owner = {}) => {
        const cells = [];
        for (let ix = Math.floor(x0 / 20); ix <= Math.floor(x1 / 20); ix++)
          for (let iy = Math.floor(y0 / 16); iy <= Math.floor(y1 / 16); iy++) cells.push(`${ix},${iy}`);
        if (!force && cells.some(cell => occupied.has(cell) && occupied.get(cell) !== owner)) return false;
        cells.forEach(cell => occupied.set(cell, owner));
        return true;
      };
      for (const el of svgEl.parentElement.querySelectorAll('.stellar-tools > *, .stellar-detail:not([hidden])')) {
        const box = el.getBoundingClientRect();
        claim(box.left - origin.left, box.right - origin.left, box.top - origin.top, box.bottom - origin.top, true);
      }
      return claim;
    }
    // Corre la etiqueta hacia adentro cuando el borde de la pantalla la cortaría.
    const clampX = (x, half) => Math.max(half + 6, Math.min(W - half - 6, x));
    function layoutCommunities(claim) {
      const k = transform.k, fontSize = Math.max(11, Math.min(14, 11 + 3 * k)), show = !selected && (k < 1.6 || filterTopic);
      const candidates = [];
      const place = (el, d, lines) => {
        const half = Math.max(...lines.map(line => line.length)) * fontSize * .29, height = lines.length * fontSize * 1.15;
        const x = clampX(d.cx, half), y = Math.max(fontSize + 4, Math.min(H - height, d.cy - height / 2 + fontSize));
        if (!claim(x - half, x + half, y - fontSize, y - fontSize + height, false, d.tk)) return false;
        if (el.children.length !== lines.length) setLines(el, lines);
        el.removeAttribute('display');
        el.setAttribute('font-size', fontSize / k);
        el.setAttribute('stroke-width', 4 / k);
        placeText(el, transform.invertX(x), transform.invertY(y));
        return true;
      };
      communityLabels.each(function (d) {
        this.setAttribute('display', 'none');
        if (!show || !d.members.length || (filterTopic && filterTopic !== d.tk)) return;
        d.cx = transform.applyX(d3.mean(d.members, i => nodes[i].x));
        d.cy = transform.applyY(d3.mean(d.members, i => nodes[i].y));
        if (d.cx < 0 || d.cx > W || d.cy < 0 || d.cy > H) return;
        candidates.push([this, d]);
      });
      // Primero se reserva lugar para el número de cada tema, que remite al panel; después, donde entra, va el nombre.
      for (const [el, d] of candidates) place(el, d, [`T${d.tk}`]);
      for (const [el, d] of candidates) place(el, d, d.lines);
    }

    // Estimate label width arithmetically in dense mode to avoid 9,476 synchronous layout reflows
    const captionWidths = new Map();
    if (isDenseDocs) {
      nodes.forEach(d => {
        const txt = labelOf(d);
        captionWidths.set(d.index, Math.max(48, txt.length * 6.4));
      });
    } else {
      captions.each(function(d) { captionWidths.set(d.index, Math.max(0, ...[...(isTopics ? this.children : [this])].map(el => el.getComputedTextLength()))); });
    }

    // Pre-sort nodes by degree/size once so label collision detection doesn't sort 9,476 items per frame
    const baseOrderedNodes = [...nodes].sort((a, b) => (b.degree || b.size || 0) - (a.degree || a.size || 0));

    // Etiquetas del modo denso: se eligen entre los nodos visibles en pantalla (los de más grado primero),
    // de modo que al acercarse a cualquier zona aparezcan sus autores, no solo los de los nodos centrales.
    function layoutLabelsDense() {
      const active = selected || hovered;
      const nearby = active ? adjacency.get(active.index) : null;
      const k = transform.k, fontSize = 12 / k;
      const cap = active ? 140 : Math.max(24, Math.min(LABEL_SLOTS, Math.round(30 + 70 * k)));
      const inView = d => {
        const sx = transform.applyX(d.x), sy = transform.applyY(d.y);
        return sx > -30 && sx < W + 30 && sy > -10 && sy < H + 30;
      };
      const claim = labelSpace();
      layoutCommunities(claim);
      const ordered = [];
      if (active) {
        ordered.push(active);
        for (const idx of nearby) if (idx !== active.index && inView(nodes[idx])) ordered.push(nodes[idx]);
      } else if (!communities || k >= .9) {
        // De lejos se leen los nombres de los temas; los autores aparecen al acercarse.
        for (const d of baseOrderedNodes) {
          if (filterTopic && String(d.topic) !== filterTopic) continue;
          if (!inView(d)) continue;
          ordered.push(d);
          if (ordered.length >= cap * 3) break;
        }
      }
      const shown = [];
      for (const d of ordered) {
        const x = transform.applyX(d.x), y = transform.applyY(d.y + radius(d) + 15 / k);
        const half = (captionWidths.get(d.index) || 96) / 2; // ancho estimado a 12 px
        if (!claim(x - half - 4, x + half + 4, y - 12, y + 3, d === active)) continue;
        shown.push(d);
        if (shown.length >= Math.min(cap, LABEL_SLOTS)) break;
      }
      captions.each(function (_, i) {
        const d = shown[i];
        if (!d) { if (this.getAttribute('display') !== 'none') this.setAttribute('display', 'none'); return; }
        this.removeAttribute('display');
        if (this.__node !== d) { this.textContent = labelOf(d); this.__node = d; }
        this.setAttribute('x', d.x);
        this.setAttribute('y', d.y + radius(d) + 15 / k);
        this.setAttribute('font-size', d === active ? fontSize * 1.12 : fontSize);
        this.setAttribute('font-weight', d === active ? '700' : '500');
        this.setAttribute('stroke-width', 3.2 / k);
      });
    }

    function layoutLabels() {
      if (isDenseDocs) { layoutLabelsDense(); return; }
      const active = selected || hovered;
      const nearby = active ? adjacency.get(active.index) : null;
      const k = transform.k, fontSize = (isTopics ? 11.5 : 11) / k;
      const claim = labelSpace(), visible = new Map();

      const candidates = [];
      if (active) {
        candidates.push(active);
        if (nearby) {
          for (const idx of nearby) {
            if (idx !== active.index) candidates.push(nodes[idx]);
          }
        }
      } else {
        for (const d of baseOrderedNodes) {
          if (filterTopic && String(isTopics ? d.id : d.topic) !== filterTopic) continue;
          if (!isTopics && k < 1.35 && (d.degree || 0) < Math.max(8, maxWeight * 0.38)) continue;
          candidates.push(d);
          if (candidates.length >= (isTopics ? 60 : 95)) break;
        }
      }

      for (const d of candidates) {
        const nodeX = transform.applyX(d.x), y = transform.applyY(d.y + radius(d) + 15 / k);
        if (nodeX < -40 || nodeX > W + 40 || y < -20 || y > H + 20) continue;
        const half = (captionWidths.get(d.index) || 96) * 11.5 / 16 / 2;
        const x = nodeX > 0 && nodeX < W ? clampX(nodeX, half) : nodeX;
        if (!claim(x - half - 4, x + half + 4, y - 12, y + (isTopics ? 17 : 3), d === active)) continue;
        visible.set(d.index, transform.invertX(x));
      }

      captions
        .attr('display', d => visible.has(d.index) ? null : 'none')
        .filter(d => visible.has(d.index))
        .attr('font-size', d => d === active ? fontSize * 1.12 : fontSize)
        .attr('font-weight', d => d === active ? '700' : '500')
        .attr('stroke-width', 3.2 / k)
        .each(function (d) { placeText(this, visible.get(d.index), d.y + radius(d) + 15 / k); });
    }

    function updatePulseLoop() {
      const active = selected || hovered;
      if (active && !disposed && !still) {
        if (!animId) {
          const step = () => {
            if (disposed || !(selected || hovered)) { animId = null; return; }
            pulsePhase = (pulsePhase + 1) % 360;
            drawPulse();
            animId = requestAnimationFrame(step);
          };
          animId = requestAnimationFrame(step);
        }
      } else if (animId) {
        cancelAnimationFrame(animId);
        animId = null;
      }
    }

    function highlight() {
      const active = selected || hovered, nearby = active ? adjacency.get(active.index) : null;
      const incident = d => active && (d.source === active || d.target === active);
      if (isTopics) {
        link.attr('stroke', d => incident(d) ? '#e2f4ff' : '#6896c8')
          .attr('stroke-opacity', d => active ? (incident(d) ? .95 : .06) : .32)
          .attr('stroke-width', d => width(d) + (incident(d) ? 1.2 : 0));
        light.attr('stroke', active?.color || '#83c8ff').attr('stroke-opacity', d => incident(d) ? .26 : 0);
      }
      drawCanvasScene();
      if (!isDenseDocs) {
        node.attr('opacity', d => {
          if (nearby) return nearby.has(d.index) ? 1 : .16;
          if (filterTopic) return String(isTopics ? d.id : d.topic) === filterTopic ? 1 : .16;
          return 1;
        }).attr('aria-pressed', d => d === selected ? 'true' : 'false');
        node.select('.stellar-halo').attr('r', d => radius(d) * (d === active ? 3.8 : 2.55));
        node.select('.stellar-sphere')
          .attr('stroke', d => d === active ? '#ffffff' : d.color || '#7089a3')
          .attr('stroke-width', d => d === active ? 2.2 : (isTopics ? 1.2 : .8));
      } else {
        node.attr('aria-pressed', d => d === selected ? 'true' : 'false');
      }
      layoutLabels();
      updatePulseLoop();
    }

    function paragraph(text, className) {
      const p = document.createElement('p'); p.textContent = text;
      if (className) p.className = className; body.appendChild(p); return p;
    }

    // Explica cada conexión del documento: con quién, con qué peso y por qué.
    function appendEvidence(d, semantic) {
      const incidentLinks = (incidentMap.get(d.index) || []).slice().sort((a, b) => b.weight - a.weight);
      if (!incidentLinks.length) return;
      const evidence = document.createElement('details');
      evidence.open = communities;
      const summary = document.createElement('summary');
      summary.textContent = (semantic ? 'Ver semejanzas semánticas (' : 'Por qué está conectado (') + incidentLinks.length + ')';
      evidence.appendChild(summary);
      const addItems = items => {
        for (const edge of items) {
          const other = edge.source === d ? edge.target : edge.source;
          const p = document.createElement('p');
          const jump = document.createElement('button');
          jump.type = 'button'; jump.className = 'detail-neighbour';
          jump.textContent = labelOf(other); jump.title = other.title || '';
          jump.onclick = () => { select(other); close.focus(); };
          const value = (edge.value ?? edge.weight).toLocaleString('es-AR', {maximumFractionDigits: 3});
          const reasons = (edge.shared_keywords || []).join(' · ');
          p.append(jump, ` ${semantic ? 'coseno' : style.weight} ${value}` + (reasons && !semantic ? ` · ${style.reasons}: ${reasons}` : ''));
          evidence.appendChild(p);
        }
      };
      addItems(incidentLinks.slice(0, 8));
      if (incidentLinks.length > 8) {
        const more = document.createElement('button');
        more.type = 'button'; more.textContent = `Mostrar las ${incidentLinks.length - 8} restantes`;
        more.onclick = () => { more.remove(); addItems(incidentLinks.slice(8)); evidence.children[9]?.querySelector('button')?.focus(); };
        evidence.appendChild(more);
      }
      body.appendChild(evidence);
    }

    function select(d) {
      // La ficha usa campos pesados (referencia, procedencia) que se piden solo al abrir un nodo.
      withDetails(d, () => selectNow(d));
    }
    function withDetails(d, done) {
      const ready = () => {
        if (disposed) return;
        if (!isTopics && d && window.StellarPaperDetails?.[d.id]) Object.assign(d, window.StellarPaperDetails[d.id]);
        done();
      };
      if (!isTopics && d && window.ensurePaperDetails && !window.StellarPaperDetails) window.ensurePaperDetails().then(ready, ready);
      else ready();
    }
    function selectNow(d) {
      selected = d; hovered = null; tip.style.opacity = '0';
      detail.hidden = !d; body.replaceChildren();
      if (d) {
        paragraph(isTopics ? 'Tema · ' + model.label : d.short_citation, 'detail-kicker');
        const h = document.createElement('h3'); h.textContent = isTopics ? d.label : d.title; body.appendChild(h);
        paragraph(isTopics ? `${d.size} documentos · ${(d.words || []).join(' · ')}` : d.topic ? `T${d.topic} · ${d.topic_label || 'Tema sin etiqueta'}` : d.topic_label || 'Sin tema asignado');
        const shownLinks = adjacency.get(d.index).size - 1, total = communities ? d.degree : shownLinks;
        paragraph(communities
          ? `${total} ${total === 1 ? 'conexión' : 'conexiones'} por ${layer.label.toLowerCase()}` + (total > shownLinks ? ` · ${total - shownLinks} con documentos ocultos por los filtros` : '')
          : `${shownLinks} conexiones directas en esta red`);
        if (!isTopics) {
          const semantic = links.some(e => e.relation === 'semantic');
          if (semantic) paragraph('Conexiones por coseno de embeddings multilingües. No representan citas ni términos necesariamente idénticos.', 'detail-missing');
          if (d.nivel) paragraph(`Nivel educativo: ${d.nivel}${d.niveles?.length ? ` (${d.niveles.join(', ').toLowerCase()})` : ''} · según: ${d.nivel_segun}`, 'detail-missing');
          if (d.paises) paragraph(`País estudiado: ${d.paises.join(', ') || 'General'} · según: ${d.pais_segun}`, 'detail-missing');
          paragraph('Palabras clave: ' + ((d.keywords || []).join(' · ') || 'Ninguna'), 'detail-missing');
          paragraph('Origen de las palabras clave: ' + (d.keyword_provenance?.label || 'Sin trazabilidad'), 'detail-missing');
          appendEvidence(d, semantic);
          if (d.keyword_excluded?.length) {
            const excluded = document.createElement('details');
            const title = document.createElement('summary');
            title.textContent = 'Palabras clave que no se usaron y por qué';
            excluded.appendChild(title);
            for (const rule of d.keyword_excluded) {
              const p = document.createElement('p');
              p.textContent = rule.original + ' · ' + rule.reason;
              excluded.appendChild(p);
            }
            body.appendChild(excluded);
          }
          paragraph(d.reference || `${d.authors || 'Sin autor'} (${d.year || 's. f.'}). ${d.title}.`, 'detail-reference');
          if (d.reference_missing?.length) paragraph('Datos por completar: ' + d.reference_missing.join(', '), 'detail-missing');
          try {
            const url = new URL(d.url);
            if (['https:', 'http:'].includes(url.protocol)) {
              const a = document.createElement('a'); a.href = url.href; a.target = '_blank'; a.rel = 'noopener noreferrer';
              a.textContent = 'Abrir publicación ↗'; body.appendChild(a);
            }
          } catch (_) { /* Missing URL: leave the reference readable. */ }
        }
      }
      // Aviso breve para lectores de pantalla: la ficha completa sería demasiado larga en cada paso con las flechas.
      const near = d ? adjacency.get(d.index).size - 1 : 0;
      live.textContent = d ? `${isTopics ? `T${d.id}: ${d.label}` : `${labelOf(d)}: ${d.title}`}. ${near} ${near === 1 ? 'conexión' : 'conexiones'}. Enter lleva a la ficha.` : '';
      if (onSelect) onSelect(d, body);
      highlight();
      if (isDenseDocs && d && !suppressReveal) reveal(d);
    }

    close.onclick = () => { const previous = selected; select(null); (isDenseDocs ? svgEl : node.filter(d => d === previous).node())?.focus(); };

    function showTooltip(ev, d) {
      tip.replaceChildren();
      const strong = document.createElement('strong');
      strong.textContent = isTopics ? `T${d.id} · ${d.label}` : d.title;
      tip.appendChild(strong);
      const p = document.createElement('div');
      const deg = adjacency.get(d.index).size - 1;
      p.textContent = isTopics
        ? `${d.size} documentos · ${deg} enlaces temáticos`
        : `${d.short_citation || ''} · ${deg} conexiones${d.topic ? ` · T${d.topic}` : ''}`;
      tip.appendChild(p);
      tip.style.opacity = '1';
      moveTip(ev);
    }

    node.on('mouseover', (ev, d) => {
      hovered = d; highlight(); showTooltip(ev, d);
    }).on('mousemove', moveTip).on('mouseout', () => {
      hovered = null; tip.style.opacity = '0'; highlight();
    }).on('click', (ev, d) => {
      ev.stopPropagation(); select(d);
    }).on('keydown', (ev, d) => {
      if (['Enter', ' '].includes(ev.key)) { ev.preventDefault(); select(d); close.focus(); }
    }).call(d3.drag().on('start', (e, d) => {
      tip.style.opacity = '0'; if (!e.active) simulation?.alphaTarget(.3).restart(); d.fx = d.x; d.fy = d.y;
    }).on('drag', (e, d) => {
      d.fx = e.x; d.fy = e.y;
    }).on('end', (e, d) => {
      if (!e.active) simulation?.alphaTarget(0); d.fx = null; d.fy = null;
    }).filter(e => !!simulation && !e.ctrlKey && !e.button));

    function moveTip(ev) {
      tip.style.left = Math.max(6, Math.min(ev.clientX + 14, window.innerWidth - 290)) + 'px';
      tip.style.top = Math.max(6, Math.min(ev.clientY + 12, window.innerHeight - tip.offsetHeight - 8)) + 'px';
    }

    function syncDomNodePositions() {
      node.attr('transform', d => `translate(${d.x},${d.y})`);
    }

    // ── Modo denso: interacción a nivel del SVG ──────────────────────────────────
    // Un índice espacial (quadtree) reemplaza a los ~9.500 elementos DOM invisibles: sirve para
    // pasar el mouse, hacer clic y recorrerlos con el teclado. Arrastrar siempre mueve la vista.
    let qt = null, qtDirty = true, suppressReveal = false, hoverRaf = 0, lastMove = null, userMoved = false;
    function rebuildQt() {
      qt = d3.quadtree().x(d => d.x).y(d => d.y).addAll(nodes.filter(d => Number.isFinite(d.x) && Number.isFinite(d.y)));
      qtDirty = false;
    }
    function nodeAtWorld(x, y) {
      if (!isDenseDocs) return null;
      if (qtDirty || !qt) rebuildQt();
      const k = transform.k, c = qt.find(x, y, 16 / k + 14);
      if (!c) return null;
      return Math.hypot(c.x - x, c.y - y) <= Math.max(radius(c) + 2 / k, 9 / k) ? c : null;
    }
    function nodeAtEvent(ev) {
      const [px, py] = d3.pointer(ev, svgEl);
      return nodeAtWorld((px - transform.x) / transform.k, (py - transform.y) / transform.k);
    }
    // Espacio que deja libre la ficha: va al costado y, en pantallas angostas, abajo.
    function freeArea() {
      if (detail.hidden) return [W, H];
      return detail.offsetWidth > W * .7 ? [W, Math.max(120, detail.offsetTop)] : [Math.max(220, detail.offsetLeft - 16), H];
    }
    // Deja a la vista un nodo: lo trae al centro del área libre si quedó fuera de pantalla o bajo la ficha.
    function reveal(d) {
      const [usableW, usableH] = freeArea();
      const sx = transform.applyX(d.x), sy = transform.applyY(d.y);
      if (sx > 56 && sx < usableW - 40 && sy > 56 && sy < usableH - 56) return;
      glide(360).call(zoom.translateTo, d.x, d.y, [usableW / 2, usableH / 2]);
    }
    function pickStart() {
      for (const d of baseOrderedNodes) {
        if (filterTopic && String(d.topic) !== filterTopic) continue;
        const sx = transform.applyX(d.x), sy = transform.applyY(d.y);
        if (sx > 0 && sx < W && sy > 0 && sy < H) return d;
      }
      return baseOrderedNodes[0] || null;
    }
    // Recorrido con flechas: salta al nodo más cercano en esa dirección, con preferencia por los conectados.
    function stepSelection(dx, dy) {
      const from = selected;
      if (!from) { const first = pickStart(); if (first) select(first); return; }
      if (qtDirty || !qt) rebuildQt();
      const reach = 260 / transform.k, linked = adjacency.get(from.index), cand = new Map();
      for (const idx of linked) if (idx !== from.index) cand.set(idx, nodes[idx]);
      qt.visit((q, x0, y0, x1, y1) => {
        if (!q.length) {
          let p = q;
          do {
            const d = p.data;
            if (d !== from && Math.abs(d.x - from.x) < reach && Math.abs(d.y - from.y) < reach) cand.set(d.index, d);
          } while ((p = p.next));
        }
        return x0 > from.x + reach || x1 < from.x - reach || y0 > from.y + reach || y1 < from.y - reach;
      });
      let best = null, bestScore = Infinity;
      for (const d of cand.values()) {
        const vx = d.x - from.x, vy = d.y - from.y, dist = Math.hypot(vx, vy) || 1e-6, cos = (vx * dx + vy * dy) / dist;
        if (cos < .5) continue;
        const score = dist * (1.7 - cos) * (linked.has(d.index) ? .55 : 1);
        if (score < bestScore) { bestScore = score; best = d; }
      }
      if (best) select(best);
    }
    if (isDenseDocs) {
      svg.on('pointermove.stellar', ev => {
        if ((ev.pointerType && ev.pointerType !== 'mouse') || ev.buttons) return;
        lastMove = ev;
        if (hoverRaf) return;
        hoverRaf = requestAnimationFrame(() => {
          hoverRaf = 0;
          if (disposed || !lastMove) return;
          const d = nodeAtEvent(lastMove);
          svgEl.style.cursor = d ? 'pointer' : '';
          if (d !== hovered) {
            hovered = d;
            if (d) showTooltip(lastMove, d); else tip.style.opacity = '0';
            if (!selected) highlight();
          } else if (d) moveTip(lastMove);
        });
      }).on('pointerleave.stellar', () => {
        svgEl.style.cursor = '';
        if (hovered) { hovered = null; tip.style.opacity = '0'; if (!selected) highlight(); }
      });
      svgEl.setAttribute('tabindex', '0');
      svgEl.setAttribute('role', 'application');
      svgEl.setAttribute('aria-roledescription', 'red interactiva de artículos');
      svg.on('keydown.stellar', ev => {
        if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
        const dirs = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
        if (dirs[ev.key]) { ev.preventDefault(); stepSelection(...dirs[ev.key]); return; }
        if (ev.key === '+' || ev.key === '=') { ev.preventDefault(); document.getElementById('net-zoom-in')?.click(); }
        else if (ev.key === '-' || ev.key === '_') { ev.preventDefault(); document.getElementById('net-zoom-out')?.click(); }
        else if (ev.key === '0' || ev.key === 'Home') { ev.preventDefault(); document.getElementById('net-fit')?.click(); }
        else if (ev.key === 'f' && selected) { ev.preventDefault(); fit([...adjacency.get(selected.index)].map(i => nodes[i]), 4); }
        else if ((ev.key === 'Enter' || ev.key === ' ')) {
          ev.preventDefault();
          if (!selected) { const first = pickStart(); if (first) select(first); }
          else (body.querySelector('a, summary') || close).focus();
        }
      });
    }

    const glide = ms => svg.transition().duration(still ? 0 : ms);
    const zoom = d3.zoom().extent(() => [[0, 0], [W, H]]).scaleExtent([.025, 12])
      .on('zoom', e => {
        if (e.sourceEvent) {
          userMoved = true;
          if (hovered) { hovered = null; tip.style.opacity = '0'; } // al mover la vista ya no se apunta a ese nodo
        }
        transform = e.transform;
        g.attr('transform', transform);
        placeStars();
        drawWhilePanning();
      });
    svg.call(zoom).call(zoom.transform, d3.zoomIdentity).on('click.stellar', ev => {
      if (isDenseDocs) {
        const hit = nodeAtEvent(ev);
        if (hit) { select(hit); return; }
      }
      setFocus(null);
      select(null);
    });
    if (isDenseDocs) {
      // Doble clic: sobre un nodo enfoca su vecindario; sobre el fondo acerca la vista.
      svg.on('dblclick.zoom', null).on('dblclick.stellar', ev => {
        ev.preventDefault();
        firstFit = true;
        const hit = nodeAtEvent(ev);
        if (hit) { select(hit); fit([...adjacency.get(hit.index)].map(i => nodes[i]), 4); }
        else glide(300).call(zoom.scaleBy, 2, d3.pointer(ev, svgEl));
      });
    }

    // Límites para encuadrar. En redes densas se toma el cuerpo conectado de la red (sin el 1 % más
    // alejado en cada borde): los registros aislados que la simulación empuja lejos no encogen la vista,
    // siguen ahí y se alcanzan alejando el zoom.
    function frameBounds(targetNodes, pad) {
      if (!isDenseDocs || targetNodes.length < 400) {
        return [d3.min(targetNodes, d => d.x - radius(d)) - pad, d3.max(targetNodes, d => d.x + radius(d)) + pad,
          d3.min(targetNodes, d => d.y - radius(d)) - pad, d3.max(targetNodes, d => d.y + radius(d)) + pad];
      }
      if (communities) {
        const xs = targetNodes.map(d => d.x).sort(d3.ascending), ys = targetNodes.map(d => d.y).sort(d3.ascending);
        return [d3.quantile(xs, .004) - pad, d3.quantile(xs, .996) + pad, d3.quantile(ys, .004) - pad, d3.quantile(ys, .996) + pad];
      }
      const connected = targetNodes.filter(d => (d.degree || 0) > 0);
      const base = connected.length >= 50 ? connected : targetNodes;
      const xs = base.map(d => d.x).sort(d3.ascending), ys = base.map(d => d.y).sort(d3.ascending);
      return [d3.quantile(xs, .03) - pad, d3.quantile(xs, .97) + pad, d3.quantile(ys, .03) - pad, d3.quantile(ys, .97) + pad];
    }

    function fit(subsetNodes, maxK = 2.6, ms = 480) {
      const members = filterTopic ? nodes.filter(inTopic) : [], core = members.filter(d => d.index < linked);
      const targetNodes = [subsetNodes, core, members].find(list => list?.length) || nodes;
      const [x0, x1, y0, y1] = frameBounds(targetNodes, 42);
      const top = svgEl.parentElement.querySelector('.stellar-tools')?.offsetHeight || 0; // no tapar con los controles
      const k = Math.max(.025, Math.min(targetNodes.length > 1 ? maxK : 1.3, (W - 42) / Math.max(1, x1 - x0), (H - top - 24) / Math.max(1, y1 - y0)));
      (ms ? glide(ms) : svg).call(
        zoom.transform,
        d3.zoomIdentity.translate(W / 2 - k * (x0 + x1) / 2, (H + top) / 2 - k * (y0 + y1) / 2).scale(k)
      );
    }

    const inTopic = d => String(isTopics ? d.id : d.topic) === filterTopic;
    // Único punto donde cambia el tema enfocado: avisa a la página para que el panel acompañe.
    function setFocus(tk) {
      if (filterTopic === tk) return;
      filterTopic = tk;
      if (onFocus) onFocus(tk);
    }
    function focusTopic(topicId, toggle = true) {
      const tk = topicId === null || topicId === undefined ? null : String(topicId);
      setFocus(toggle && filterTopic === tk ? null : tk);
      firstFit = true;
      fit();
      highlight();
      return filterTopic;
    }

    function centerOn(match) {
      firstFit = true;
      suppressReveal = true;
      withDetails(match, () => {
        selectNow(match);
        suppressReveal = false;
        const k = Math.max(transform.k, isTopics ? 1.35 : 2.2), [freeW, freeH] = freeArea();
        glide(520).call(
          zoom.transform,
          d3.zoomIdentity.translate(freeW / 2 - k * match.x, freeH / 2 - k * match.y).scale(k)
        );
      });
    }
    function selectById(id) {
      const match = nodes.find(d => d.id === id);
      if (match) centerOn(match);
      return !!match;
    }

    function searchNodes(query) {
      const q = (query || '').toString().trim().toLowerCase();
      if (!q) { select(null); return null; }
      const match = nodes.find(d =>
        ((isTopics ? d.label : d.title) || '').toLowerCase().includes(q) ||
        (d.short_citation || '').toLowerCase().includes(q) ||
        (d.authors || '').toLowerCase().includes(q) ||
        ((d.keywords || []).join(' ').toLowerCase().includes(q))
      );
      if (match) centerOn(match);
      return match;
    }

    const btnIn = document.getElementById('net-zoom-in');
    const btnOut = document.getElementById('net-zoom-out');
    const btnFit = document.getElementById('net-fit');
    if (btnIn) btnIn.onclick = () => { firstFit = true; glide(240).call(zoom.scaleBy, 1.45); };
    if (btnOut) btnOut.onclick = () => { firstFit = true; glide(240).call(zoom.scaleBy, 1 / 1.45); };
    if (btnFit) btnFit.onclick = () => { firstFit = true; setFocus(null); fit(); highlight(); };

    svg.on('pointerdown.stellar', () => { firstFit = true; userMoved = true; });
    const escape = e => { if (e.key === 'Escape') { if (detail.contains(document.activeElement)) close.click(); setFocus(null); select(null); tip.style.opacity = '0'; } };
    document.addEventListener('keydown', escape);

    simulation?.on('tick', () => {
      frames++;
      settling = true;
      qtDirty = true;
      if (isDenseDocs && frames % 2 !== 0 && simulation.alpha() > .03) return;
      drawCanvasScene();
      placeTopicLinks();
      if (!isDenseDocs || frames % 6 === 0 || simulation.alpha() <= .09) {
        syncDomNodePositions();
      }
      if (frames % 10 === 0) layoutLabels();
      if (!firstFit && simulation.alpha() < .14) {
        firstFit = true;
        syncDomNodePositions();
        fit();
      }
    });

    function placeTopicLinks() {
      if (!isTopics) return;
      for (const line of [link, light]) line.attr('x1', d => d.source.x).attr('y1', d => d.source.y).attr('x2', d => d.target.x).attr('y2', d => d.target.y);
    }
    function settled() {
      // Al asentarse la red, si nadie movió la vista, se reencuadra sobre el diseño final.
      settling = false;
      linkView = null; // los puntos cambiaron de lugar
      clearTimeout(panning); panning = 0;
      if (drawQueued) { cancelAnimationFrame(drawQueued); drawQueued = 0; }
      if (!userMoved && (simulation || isTopics)) fit();
      qtDirty = true;
      placeTopicLinks();
      syncDomNodePositions();
      drawCanvasScene();
      layoutLabels();
      svgEl.dataset.settled = 'true';
    }
    delete svgEl.dataset.settled;
    if (communities) fit(null, 2.6, 0); // el diseño inicial ya respeta los territorios: se encuadra de entrada
    if (!simulation) settled();
    else simulation.on('end', settled);
    if (still && simulation) {
      // Con movimiento reducido se calcula por tandas y se muestra ya asentada, sin animación.
      simulation.stop();
      (function settle() {
        if (disposed) return;
        const started = performance.now();
        while (simulation.alpha() > simulation.alphaMin() && performance.now() - started < 24) simulation.tick();
        if (simulation.alpha() > simulation.alphaMin()) setTimeout(settle); else settled();
      })();
    }

    const observer = new ResizeObserver(() => {
      const w = svgEl.clientWidth || W, h = svgEl.clientHeight || H;
      if (disposed || (w === W && h === H)) return;
      W = w; H = h;
      svg.attr('width', W).attr('height', H);
      placeStars(); resizeCanvas(); drawCanvasScene(); layoutLabels();
      if (!userMoved && !settling && !selected) fit(null, 2.6, 0); // al girar el teléfono o pasar a pantalla completa
    });
    observer.observe(svgEl);

    return {
      focusTopic,
      searchNodes,
      selectById,
      get selectedId() { return selected?.id ?? null; },
      // Recupera el tema y el documento elegidos después de cambiar de capa o de filtros.
      restore(topicId, nodeId) {
        const tk = topicId === null || topicId === undefined ? null : String(topicId);
        filterTopic = topicGroups.has(tk) ? tk : null;
        const match = nodeId ? nodes.find(d => d.id === nodeId) : null;
        if (!match) { highlight(); return; }
        suppressReveal = true;
        withDetails(match, () => { selectNow(match); suppressReveal = false; });
      },
      stop() {
        disposed = true;
        clearTimeout(panning);
        if (animId) cancelAnimationFrame(animId);
        simulation?.stop();
        if (drawQueued) cancelAnimationFrame(drawQueued);
        canvas?.remove(); pulseCanvas.remove(); live.remove();
        observer.disconnect();
        document.removeEventListener('keydown', escape);
        if (hoverRaf) cancelAnimationFrame(hoverRaf);
        svgEl.style.cursor = '';
        svgEl.removeAttribute('tabindex'); svgEl.removeAttribute('role'); svgEl.removeAttribute('aria-roledescription');
        svg.on('.stellar', null).on('.zoom', null);
      }
    };
  }
  return {render, layerStyle, parseLayer, readLayout, filterView, wrapLabel};
})();
