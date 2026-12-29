// Each lens uses a smooth, mostly neutral center and strongly bends the rim.
export function installLens(widget,target, name, radius, rim, strength) {
  const svg = 'http://www.w3.org/2000/svg';
  const defs = document.createElementNS(svg, 'svg');
  defs.classList.add('assistant-lens');
  defs.setAttribute('aria-hidden', 'true');
  const filter = document.createElementNS(svg, 'filter');
  filter.id = name;
  filter.setAttribute('color-interpolation-filters', 'sRGB');
  const map = document.createElementNS(svg, 'feImage');
  map.setAttribute('result', 'rim');
  map.setAttribute('preserveAspectRatio', 'none');
  const displacement = document.createElementNS(svg, 'feDisplacementMap');
  for (const [key, value] of Object.entries({in: 'SourceGraphic', in2: 'rim', scale: strength, xChannelSelector: 'R', yChannelSelector: 'G'})) {
    displacement.setAttribute(key, value);
  }
  filter.append(map, displacement);
  defs.append(filter);
  widget.append(defs);
  const canvas = document.createElement('canvas'), context = canvas.getContext('2d');
  if (!context) return;
  let lastWidth = 0, lastHeight = 0, lensFrame = 0;
  // A filter changes layout in some WebKit builds. Draw outside the
  // observer delivery cycle and use the final size after a navigation.
  function renderLens() {
    lensFrame = 0;
    if (!target.isConnected) return;
    const width = target.offsetWidth, height = target.offsetHeight;
    if (width < 16 || height < 16 || (width === lastWidth && height === lastHeight)) return;
    lastWidth = width;
    lastHeight = height;
    canvas.width = width;
    canvas.height = height;
    const data = context.createImageData(width, height);
    const cx = width / 2, cy = height / 2, r = Math.min(radius, cx, cy);
    // The middle transmits light unchanged. Only calculate displacement along the rim.
    const neutral = new Uint8ClampedArray([128, 128, 128, 255]);
    new Uint32Array(data.data.buffer).fill(new Uint32Array(neutral.buffer)[0]);
    const edge = Math.ceil(Math.max(r, rim));
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if (x === edge && width > edge * 2 && y > edge && y < height-edge) x = width-edge;
        const i = (y*width+x)*4;
        const dx = Math.abs(x - cx) - (cx - r), dy = Math.abs(y - cy) - (cy - r);
        const vx = Math.max(dx, 0), vy = Math.max(dy, 0), diagonal = Math.hypot(vx, vy);
        const distance = r - diagonal - Math.min(0, Math.max(dx, dy));
        const t = 1 - Math.min(1, Math.max(0, distance) / rim);
        const bend = distance < 0 ? 0 : 116 * Math.sin(t * Math.PI * .72) * t;
        const nx = diagonal ? vx / diagonal : Number(dx > dy);
        const ny = diagonal ? vy / diagonal : Number(dy >= dx);
        data.data[i] = 128 - bend * nx * Math.sign(x - cx);
        data.data[i + 1] = 128 - bend * ny * Math.sign(y - cy);
        data.data[i + 2] = 128;
        data.data[i + 3] = 255;
      }
    }
    context.putImageData(data, 0, 0);
    map.setAttribute('href', canvas.toDataURL());
    target.style.setProperty('--assistant-lens', 'url(#' + name + ')');
  }
  new ResizeObserver(([entry]) => {
    if (!lensFrame && entry.contentRect.width && entry.contentRect.height) {
      lensFrame = requestAnimationFrame(renderLens);
    }
  }).observe(target);
}
