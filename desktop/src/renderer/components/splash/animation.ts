import { CONFIG, CYCLE_DURATION, type Phase } from './config';
import { LANGUAGES, codeGlyphs } from './languages';
import { createGlyphAtlas, drawGlyph, type GlyphAtlas } from './glyphAtlas';
import { drawTerminalMark, getMarkMetrics, type WordBounds } from './terminalMark';

type Point = { x: number; y: number };
type Glyph = { character: string; color: string };
type Target = Point & { ink: boolean; letter: number };

export type Track = {
  language: number;
  center: Point;
  angle: number;
  dx: number;
  dy: number;
  speed: number;
  fontSize: number;
  opacity: number;
  spacing: number;
  length: number;
  offset: number;
};

type Particle = Glyph & { track: Track; distance: number; id: number };
type PathPoint = Point & { distance: number };
export type Stream = {
  track: Track;
  points: PathPoint[];
  targets: Target[];
  targetDistances: number[];
  entryProjection: number;
  exitProjection: number;
  entryLength: number;
  exitStart: number;
  length: number;
};
export type Assignment = {
  target: Target;
  particle: Particle;
  stream: Stream;
  startDistance: number;
  targetDistance: number;
  endDistance: number;
};

export type Scene = {
  width: number;
  height: number;
  logoFontSize: number;
  stepX: number;
  stepY: number;
  targets: Target[];
  wordBounds: WordBounds;
  tracks: Track[];
  streams: Stream[];
  particles: Particle[];
  assignments: Map<number, Assignment>;
  glyphAtlas: GlyphAtlas;
  cycle: number;
};

const SYNTAX = ['{', '}', '[', ']', '(', ')', ';', ':', '=', '<', '>'];
const modulo = (value: number, length: number) => ((value % length) + length) % length;
const mix = (start: number, end: number, amount: number) => start + (end - start) * amount;
const clamp = (value: number) => Math.max(0, Math.min(1, value));
export const easeOutQuint = (value: number) => 1 - (1 - value) ** 5;
export const easeInCubic = (value: number) => value ** 3;
const smoothstep = (value: number) => value * value * (3 - 2 * value);
const STAGES = [
  ['FLOW', CONFIG.durations.flow],
  ['CONVERGE', CONFIG.durations.converge],
  ['HOLD', CONFIG.durations.hold],
  ['DISPERSE', CONFIG.durations.disperse],
] as const;

export function getPhase(elapsed: number): { phase: Phase; progress: number; cycle: number } {
  let time = modulo(elapsed, CYCLE_DURATION);
  for (const [phase, duration] of STAGES) {
    if (time < duration) return { phase, progress: time / duration, cycle: Math.floor(elapsed / CYCLE_DURATION) };
    time -= duration;
  }
  return { phase: 'FLOW', progress: 0, cycle: Math.floor(elapsed / CYCLE_DURATION) };
}

function sampleLogo(width: number, height: number, fontSize: number) {
  const mask = document.createElement('canvas');
  mask.width = Math.ceil(width);
  mask.height = Math.ceil(height);
  const context = mask.getContext('2d', { willReadFrequently: true });
  if (!context) return { targets: [], stepX: fontSize, stepY: fontSize, wordBounds: { left: width / 2, right: width / 2, top: height / 2, bottom: height / 2 } };

  context.font = `${fontSize}px ${CONFIG.fontFamily}`;
  const widestGlyph = Math.max(...Array.from('MW@{}[]();:=>async0123', (char) => context.measureText(char).width));
  const stepX = Math.max(fontSize * CONFIG.logo.stepX, widestGlyph + 0.5);
  const stepY = fontSize * CONFIG.logo.stepY;
  context.font = '800 100px Arial, Helvetica, sans-serif';
  const reference = context.measureText(CONFIG.logo.text);
  const mark = getMarkMetrics(width);
  const widthRatio = width < CONFIG.logo.compactBreakpoint ? CONFIG.logo.compactWidthRatio : CONFIG.logo.widthRatio;
  const availableWidth = Math.max(1, width - 24 - mark.inlineWidth - mark.cursorWidth - mark.gap * 2);
  const logoSize = Math.min(
    Math.min(width * widthRatio, CONFIG.logo.maxWidth, availableWidth) / reference.width * 100,
    height * CONFIG.logo.heightRatio / (reference.actualBoundingBoxAscent + reference.actualBoundingBoxDescent) * 100,
  );
  context.font = `800 ${logoSize}px Arial, Helvetica, sans-serif`;
  const metrics = context.measureText(CONFIG.logo.text);
  const compositionWidth = metrics.width + mark.inlineWidth + mark.cursorWidth + mark.gap * 2;
  const left = (width - compositionWidth) / 2 + mark.inlineWidth + mark.gap;
  const baseline = (height + metrics.actualBoundingBoxAscent - metrics.actualBoundingBoxDescent) / 2;
  const wordBounds = { left, right: left + metrics.width, top: baseline - metrics.actualBoundingBoxAscent, bottom: baseline + metrics.actualBoundingBoxDescent };
  const letterEdges = Array.from(CONFIG.logo.text, (_, index) => left + context.measureText(CONFIG.logo.text.slice(0, index + 1)).width);
  context.fillStyle = '#ffffff';
  context.fillText(CONFIG.logo.text, left, baseline);
  const pixels = context.getImageData(0, 0, mask.width, mask.height).data;
  const targets: Target[] = [];

  // One target per measured monospace cell; the mask controls occupancy, never spacing.
  const columns = Math.floor(width / stepX);
  const rows = Math.floor(height / stepY);
  const originX = (width - (columns - 1) * stepX) / 2;
  const originY = (height - (rows - 1) * stepY) / 2;
  for (let row = 0; row < rows; row++) {
    const y = originY + row * stepY;
    for (let column = 0; column < columns; column++) {
      const x = originX + column * stepX;
      const alpha = pixels[(Math.floor(y) * mask.width + Math.floor(x)) * 4 + 3] ?? 0;
      const edgeIndex = letterEdges.findIndex((edge) => x < edge);
      // Ink can overhang the last advance, especially on a small sampling grid.
      const letter = edgeIndex < 0 ? letterEdges.length - 1 : edgeIndex;
      const target = { x, y, ink: alpha >= CONFIG.logo.maskAlpha, letter };
      if (target.ink) targets.push(target);
    }
  }
  mask.width = 0;
  mask.height = 0;
  return { targets, stepX, stepY, wordBounds };
}

function directedProjection(point: Point, track: Track) {
  return ((point.x - track.center.x) * track.dx + (point.y - track.center.y) * track.dy) * Math.sign(track.speed);
}

function pointOnTrack(track: Track, projection: number, wrap = false): Point {
  const distance = wrap ? modulo(projection + track.length / 2, track.length) - track.length / 2 : projection;
  const direction = Math.sign(track.speed);
  return { x: track.center.x + distance * track.dx * direction, y: track.center.y + distance * track.dy * direction };
}

function appendPoint(points: PathPoint[], point: Point) {
  const previous = points.at(-1);
  const distance = previous ? previous.distance + Math.hypot(point.x - previous.x, point.y - previous.y) : 0;
  if (!previous || distance > previous.distance + 0.001) points.push({ ...point, distance });
  return distance;
}

function appendCurve(points: PathPoint[], controlA: Point, controlB: Point, end: Point) {
  const start = points.at(-1)!;
  for (let index = 1; index <= 48; index++) {
    const t = index / 48;
    const inverse = 1 - t;
    appendPoint(points, {
      x: inverse ** 3 * start.x + 3 * inverse ** 2 * t * controlA.x + 3 * inverse * t ** 2 * controlB.x + t ** 3 * end.x,
      y: inverse ** 3 * start.y + 3 * inverse ** 2 * t * controlA.y + 3 * inverse * t ** 2 * controlB.y + t ** 3 * end.y,
    });
  }
}

function createStream(track: Track, targets: Target[], stepX: number): Stream {
  const first = targets[0]!;
  const last = targets.at(-1)!;
  const bend = Math.max(100, track.spacing * 14);
  const entryProjection = directedProjection(first, track) - bend;
  const exitProjection = directedProjection(last, track) + bend;
  const entrance = pointOnTrack(track, entryProjection);
  const exit = pointOnTrack(track, exitProjection);
  const direction = Math.sign(track.speed);
  const points: PathPoint[] = [];
  appendPoint(points, entrance);
  appendCurve(points,
    { x: entrance.x + track.dx * direction * bend * 0.55, y: entrance.y + track.dy * direction * bend * 0.55 },
    { x: first.x - bend * 0.35, y: first.y }, first);
  const entryLength = points.at(-1)!.distance;
  const targetDistances = [entryLength];
  // A single serpentine route feeds every cell. There are no independently flying rows.
  for (let index = 1; index < targets.length; index++) {
    const previous = targets[index - 1]!;
    const target = targets[index]!;
    if (target.y !== previous.y) {
      const rowDirection = index > 1 && targets[index - 2]!.y === previous.y
        ? Math.sign(previous.x - targets[index - 2]!.x) : 1;
      const outsideX = rowDirection > 0 ? Math.max(previous.x, target.x) + stepX : Math.min(previous.x, target.x) - stepX;
      appendPoint(points, { x: outsideX, y: previous.y });
      appendPoint(points, { x: outsideX, y: target.y });
    }
    targetDistances.push(appendPoint(points, target));
  }
  const exitStart = points.at(-1)!.distance;
  const lastDirection = targets.length > 1 ? Math.sign(last.x - targets.at(-2)!.x) || 1 : 1;
  appendCurve(points,
    { x: last.x + bend * 0.35 * lastDirection, y: last.y },
    { x: exit.x - track.dx * direction * bend * 0.55, y: exit.y - track.dy * direction * bend * 0.55 }, exit);
  return { track, targets, points, targetDistances, entryProjection, exitProjection, entryLength, exitStart, length: points.at(-1)!.distance };
}

export function streamPosition(stream: Stream, distance: number): Point & { angle: number } {
  if (distance <= 0) return { ...pointOnTrack(stream.track, stream.entryProjection + distance), angle: stream.track.angle };
  if (distance >= stream.length) return { ...pointOnTrack(stream.track, stream.exitProjection + distance - stream.length, true), angle: stream.track.angle };
  let low = 0;
  let high = stream.points.length - 1;
  while (high - low > 1) {
    const middle = Math.floor((low + high) / 2);
    if (stream.points[middle]!.distance < distance) low = middle;
    else high = middle;
  }
  const start = stream.points[low]!;
  const end = stream.points[high]!;
  const amount = (distance - start.distance) / (end.distance - start.distance);
  const tangent = Math.atan2(end.y - start.y, end.x - start.x);
  const angle = tangent > Math.PI / 2 ? tangent - Math.PI : tangent < -Math.PI / 2 ? tangent + Math.PI : tangent;
  return { x: mix(start.x, end.x, amount), y: mix(start.y, end.y, amount), angle };
}

export function trackPosition(particle: Particle, elapsed: number): Point {
  const track = particle.track;
  const distance = modulo(particle.distance + track.offset + elapsed / 1000 * track.speed + track.length / 2, track.length) - track.length / 2;
  return { x: track.center.x + distance * track.dx, y: track.center.y + distance * track.dy };
}

export function createScene(width: number, height: number, pixelRatio = 1): Scene {
  const logoFontSize = width < CONFIG.logo.narrowBreakpoint ? CONFIG.logo.narrowFontSize
    : width < CONFIG.logo.compactBreakpoint ? CONFIG.logo.compactFontSize : CONFIG.logo.fontSize;
  const sample = sampleLogo(width, height, logoFontSize);
  const trackTargets: Target[][] = Array.from({ length: CONFIG.tracks.count }, () => []);
  for (let letter = 0; letter < LANGUAGES.length; letter++) {
    const cells = sample.targets.filter((target) => target.letter === letter);
    const rows = [...new Set(cells.map((target) => target.y))];
    const owners = trackTargets.map((_, index) => index).filter((index) => index % LANGUAGES.length === letter);
    rows.forEach((y, rowIndex) => {
      const owner = owners[Math.min(owners.length - 1, Math.floor(rowIndex / rows.length * owners.length))]!;
      const row = cells.filter((target) => target.y === y).sort((a, b) => rowIndex % 2 ? b.x - a.x : a.x - b.x);
      trackTargets[owner]!.push(...row);
    });
  }
  const measuring = document.createElement('canvas').getContext('2d');
  const tracks: Track[] = [];
  const particles: Particle[] = [];
  for (let index = 0; index < CONFIG.tracks.count; index++) {
    const degrees = CONFIG.tracks.angles[index % CONFIG.tracks.angles.length]!;
    const direction = degrees > 90 || degrees <= -90 ? -1 : 1;
    const angle = (degrees > 90 ? degrees - 180 : degrees <= -90 ? degrees + 180 : degrees) * Math.PI / 180;
    const dx = Math.cos(angle);
    const dy = Math.sin(angle);
    const fontSize = CONFIG.tracks.fontSizes[index % CONFIG.tracks.fontSizes.length]!;
    if (measuring) measuring.font = `${fontSize}px ${CONFIG.fontFamily}`;
    const spacing = Math.max(measuring?.measureText('M').width ?? fontSize * 0.65, fontSize * 0.6) * CONFIG.tracks.characterSpacing;
    // Project the viewport onto the track. Both wrap points remain outside its bounds.
    const projectedLength = Math.abs(dx) * width + Math.abs(dy) * height;
    const language = index % LANGUAGES.length;
    const source = codeGlyphs(`${LANGUAGES[language]!.source}    `, LANGUAGES[language]!.id);
    const minimumCells = trackTargets[index]!.length * 2 + 80;
    const count = Math.ceil(((projectedLength + CONFIG.tracks.edgePadding * 2) / spacing + minimumCells) / source.length) * source.length;
    const offset = (((index * 7) % 13) / 12 - 0.5) * 0.68;
    const normalExtent = Math.abs(dy) * width + Math.abs(dx) * height;
    const normalOffset = Math.sign(offset) * Math.max(Math.abs(offset * normalExtent), getMarkMetrics(width).squareSize * 0.8);
    const track: Track = {
      language,
      center: { x: width / 2 - dy * normalOffset, y: height / 2 + dx * normalOffset },
      angle, dx, dy,
      speed: direction * CONFIG.tracks.speed * (1 + ((index % 5) / 4 - 0.5) * CONFIG.tracks.speedVariation),
      fontSize,
      opacity: CONFIG.tracks.opacities[index % CONFIG.tracks.opacities.length]!,
      spacing,
      length: count * spacing,
      offset: index * 31.7,
    };
    tracks.push(track);
    for (let cell = 0; cell < count; cell++) {
      particles.push({ ...source[cell % source.length]!, track, distance: cell * spacing, id: particles.length });
    }
  }
  const streams = tracks.flatMap((track, index) => trackTargets[index]!.length ? [createStream(track, trackTargets[index]!, sample.stepX)] : []);
  const mutations = Object.values(CONFIG.colors).flatMap((color) => SYNTAX.map((character) => ({ character, color })));
  const glyphAtlas = createGlyphAtlas([...particles, ...mutations], [logoFontSize, ...tracks.map(({ fontSize }) => fontSize)], pixelRatio);
  return { width, height, logoFontSize, ...sample, tracks, streams, particles, glyphAtlas, assignments: new Map(), cycle: -1 };
}

export function disposeScene(scene: Scene) {
  scene.glyphAtlas.canvas.width = 0;
  scene.glyphAtlas.canvas.height = 0;
  scene.glyphAtlas.fonts.clear();
}

function prepareCycle(scene: Scene, cycle: number) {
  if (scene.cycle === cycle) return;
  scene.cycle = cycle;
  scene.assignments.clear();
  const startTime = cycle * CYCLE_DURATION + CONFIG.durations.flow;
  const endTime = (cycle + 1) * CYCLE_DURATION;
  for (const stream of scene.streams) {
    const track = stream.track;
    const queue = scene.particles.filter((particle) => particle.track === track)
      .map((particle) => ({ particle, projection: directedProjection(trackPosition(particle, startTime), track) }))
      .filter(({ projection }) => projection <= stream.entryProjection - track.spacing)
      .sort((a, b) => a.projection - b.projection)
      .slice(-stream.targets.length);
    if (!queue.length) continue;
    const advance = Math.abs(track.speed) * (endTime - startTime) / 1000;
    const firstEnd = queue[0]!.projection + advance;
    const laps = Math.max(0, Math.ceil((stream.exitProjection + track.spacing - firstEnd) / track.length));
    queue.forEach(({ particle, projection }, index) => {
      scene.assignments.set(particle.id, {
        particle, stream, target: stream.targets[index]!,
        startDistance: projection - stream.entryProjection,
        targetDistance: stream.targetDistances[index]!,
        endDistance: stream.length + projection + advance + laps * track.length - stream.exitProjection,
      });
    });
  }
}

export function convergeDistance(assignment: Assignment, progress: number) {
  return mix(assignment.startDistance, assignment.targetDistance, easeOutQuint(progress));
}

export function disperseDistance(assignment: Assignment, progress: number) {
  const travel = assignment.endDistance - assignment.targetDistance;
  const velocity = Math.abs(assignment.particle.track.speed) * CONFIG.durations.disperse / 1000;
  // Accelerate out of the grid and meet the original track at exactly its flow speed.
  return assignment.targetDistance + progress ** 3 * ((4 - 3 * progress) * travel + (progress - 1) * velocity);
}

export function convergePosition(assignment: Assignment, progress: number): Point {
  return streamPosition(assignment.stream, convergeDistance(assignment, progress));
}

export function dispersePosition(assignment: Assignment, progress: number): Point {
  return streamPosition(assignment.stream, disperseDistance(assignment, progress));
}

export function backgroundPosition(particle: Particle, elapsed: number, state = getPhase(elapsed)): Point {
  const { phase, progress, cycle } = state;
  const track = particle.track;
  if (phase === 'FLOW') return trackPosition(particle, elapsed);
  const direction = Math.sign(track.speed);
  if (phase === 'CONVERGE' || phase === 'HOLD') {
    const start = trackPosition(particle, cycle * CYCLE_DURATION + CONFIG.durations.flow);
    const departure = phase === 'HOLD' ? 1 : progress;
    const distance = track.speed * CONFIG.durations.converge / 1000 * departure + direction * track.length * 2 * departure ** 3;
    return { x: start.x + track.dx * distance, y: start.y + track.dy * distance };
  }
  const end = trackPosition(particle, (cycle + 1) * CYCLE_DURATION);
  const distance = -direction * track.length * 2;
  const amount = easeInCubic(progress);
  const inverse = 1 - amount;
  const startWeight = inverse ** 3 + 3 * inverse ** 2 * amount * 0.76;
  const offset = distance * startWeight - 3 * inverse * amount ** 2 * track.speed * CONFIG.durations.disperse / 1000 / 9;
  // Hidden streams travel in from beyond the viewport; opacity never creates a stream.
  return { x: end.x + track.dx * offset, y: end.y + track.dy * offset };
}

export function drawScene(context: CanvasRenderingContext2D, scene: Scene, elapsed: number, reducedMotion = false): Phase {
  const state = getPhase(elapsed);
  const phase = reducedMotion ? 'HOLD' : state.phase;
  prepareCycle(scene, state.cycle);
  // Clear the entire backing store on EVERY frame, including HOLD. No retained pixels.
  context.save();
  context.resetTransform();
  context.clearRect(0, 0, context.canvas.width, context.canvas.height);
  context.restore();
  context.textAlign = 'center';
  context.textBaseline = 'middle';

  for (const particle of scene.particles) {
    if (particle.character === ' ') continue;
    const assignment = scene.assignments.get(particle.id);
    const track = particle.track;
    if (!assignment && phase === 'HOLD') continue;
    let point = backgroundPosition(particle, elapsed, state);
    let opacity = track.opacity;
    let angle = track.angle;
    let fontSize = track.fontSize;
    let character = particle.character;
    if (assignment && phase !== 'FLOW') {
      const distance = phase === 'DISPERSE' ? disperseDistance(assignment, state.progress)
        : phase === 'HOLD' ? assignment.targetDistance : convergeDistance(assignment, state.progress);
      const stream = assignment.stream;
      const amount = smoothstep(clamp(distance / stream.entryLength)) * (1 - smoothstep(clamp((distance - stream.exitStart) / (stream.length - stream.exitStart))));
      const position = streamPosition(stream, distance);
      point = position;
      const rotation = phase === 'CONVERGE' ? 1 - smoothstep(clamp((state.progress - 0.85) / 0.15))
        : phase === 'DISPERSE' ? smoothstep(clamp(state.progress / 0.1)) : 0;
      angle = position.angle * rotation;
      fontSize = mix(fontSize, scene.logoFontSize, amount);
      opacity = mix(track.opacity, 1, amount);
      if (phase === 'HOLD' && !reducedMotion && particle.id % Math.round(1 / CONFIG.logo.mutationFraction) === 0) {
        const holdElapsed = state.progress * CONFIG.durations.hold;
        // Change a few glyphs briefly, then restore them before DISPERSE begins.
        if (holdElapsed > CONFIG.logo.mutationInterval && holdElapsed < CONFIG.logo.mutationInterval * 2) {
          character = SYNTAX[particle.id % SYNTAX.length]!;
        }
      }
    }
    if (opacity < 0.001 || point.x < -32 || point.x > scene.width + 32 || point.y < -32 || point.y > scene.height + 32) continue;
    context.save();
    context.translate(point.x, point.y);
    context.rotate(angle);
    context.globalAlpha = opacity;
    if (Math.abs(angle) < 0.000001 && Math.abs(fontSize - scene.logoFontSize) < 0.000001) {
      // Native text preserves subpixel sharpness in the fixed-size, upright word grid.
      context.font = `${scene.logoFontSize}px ${CONFIG.fontFamily}`;
      context.fillStyle = particle.color;
      context.fillText(character, 0, 0);
    } else {
      drawGlyph(context, scene.glyphAtlas, { character, color: particle.color }, fontSize);
    }
    context.restore();
  }
  drawTerminalMark(context, scene, phase, state.progress, elapsed, reducedMotion);
  return phase;
}
