import { CONFIG, type Phase } from './config';

export type WordBounds = { left: number; right: number; top: number; bottom: number };
type MarkScene = { width: number; height: number; wordBounds: WordBounds };
type GlyphName = 'D' | 'colon' | 'backslash' | 'chevron';

const GLYPHS = [
  { name: 'D', sourceX: 40, sourceY: 40, inlineX: 20.5, color: CONFIG.colors.variable },
  { name: 'colon', sourceX: 90, sourceY: 40, inlineX: 48, color: CONFIG.colors.comment },
  { name: 'backslash', sourceX: 40, sourceY: 90, inlineX: 73.5, color: CONFIG.colors.variable },
  { name: 'chevron', sourceX: 90, sourceY: 90, inlineX: 110.5, color: CONFIG.colors.keyword },
] as const;

let paths: Record<GlyphName, Path2D> | undefined;

function getPaths(): Record<GlyphName, Path2D> {
  // Preserve the four contours from logo_code.txt, without its optional background.
  paths ??= {
    D: new Path2D('M 24 22 H 38 A 18 18 0 0 1 38 58 H 24 Z'),
    colon: new Path2D('M 95 30 A 5 5 0 1 0 85 30 A 5 5 0 1 0 95 30 Z M 95 50 A 5 5 0 1 0 85 50 A 5 5 0 1 0 95 50 Z'),
    backslash: new Path2D('M 27 74 L 53 106'),
    chevron: new Path2D('M 77 74 L 103 90 L 77 106'),
  };
  return paths;
}

export function getMarkMetrics(width: number) {
  const compact = width < CONFIG.logo.compactBreakpoint;
  const inlineScale = compact ? CONFIG.terminal.compactInlineScale : CONFIG.terminal.inlineScale;
  return {
    squareSize: 128 * inlineScale,
    inlineWidth: 128 * inlineScale * CONFIG.terminal.glyphWidthRatio,
    cursorWidth: compact ? 8 : 20,
    gap: compact ? CONFIG.terminal.compactGap : CONFIG.terminal.gap,
    inlineScale,
  };
}

export function getTerminalState(
  scene: MarkScene,
  phase: Phase,
  progress: number,
  elapsed: number,
  reducedMotion = false,
) {
  const metrics = getMarkMetrics(scene.width);
  const time = Math.max(0, Math.min(1, progress));
  const enter = Math.min(1, time / CONFIG.terminal.convergeTravelEnd);
  const leave = Math.max(0, (time - CONFIG.terminal.disperseTravelStart) / (1 - CONFIG.terminal.disperseTravelStart));
  const amount = reducedMotion || phase === 'HOLD' ? 1
    : phase === 'CONVERGE' ? 1 - (1 - enter) ** 5
    : phase === 'DISPERSE' ? 1 - leave * leave * (3 - 2 * leave)
    : 0;
  const squareScale = metrics.squareSize / 128;
  const inlineLeft = scene.wordBounds.left - metrics.gap - metrics.inlineWidth;
  const inlineY = (scene.wordBounds.top + scene.wordBounds.bottom) / 2;
  const centerX = scene.width / 2 + (inlineLeft + metrics.inlineWidth / 2 - scene.width / 2) * amount;
  const centerY = scene.height / 2 + (inlineY - scene.height / 2) * amount;
  const horizontal = 1 - (1 - amount) ** 2;

  // Separate columns before closing rows, keeping D and the backslash distinct.
  const glyphs = GLYPHS.map((glyph) => {
    const squareX = (glyph.sourceX - 64) * squareScale;
    const inlineX = (glyph.inlineX - 64) * metrics.inlineScale * CONFIG.terminal.glyphWidthRatio;
    return {
      name: glyph.name,
      x: centerX + squareX + (inlineX - squareX) * horizontal,
      y: centerY + (glyph.sourceY - 64) * squareScale * (1 - amount ** 2),
      scale: metrics.inlineScale,
      widthRatio: CONFIG.terminal.glyphWidthRatio,
      color: glyph.color,
      sourceX: glyph.sourceX,
      sourceY: glyph.sourceY,
    };
  });

  return {
    glyphs,
    inlineProgress: amount,
    cursor: {
      visible: reducedMotion || (phase === 'HOLD' && Math.floor(elapsed / CONFIG.terminal.cursorBlinkMs) % 2 === 0),
      x: scene.wordBounds.right + metrics.gap + metrics.cursorWidth / 2,
      y: scene.wordBounds.bottom,
      width: metrics.cursorWidth,
      fontSize: Math.max(16, (scene.wordBounds.bottom - scene.wordBounds.top) * 0.82),
      color: CONFIG.colors.keyword,
    },
  };
}

export function drawTerminalMark(
  context: CanvasRenderingContext2D,
  scene: MarkScene,
  phase: Phase,
  progress: number,
  elapsed: number,
  reducedMotion = false,
) {
  const state = getTerminalState(scene, phase, progress, elapsed, reducedMotion);
  const contours = getPaths();
  context.save();
  context.globalAlpha = 1;
  for (const glyph of state.glyphs) {
    context.save();
    context.translate(glyph.x, glyph.y);
    context.scale(glyph.scale * glyph.widthRatio, glyph.scale);
    context.translate(-glyph.sourceX, -glyph.sourceY);
    context.lineWidth = 9;
    context.lineJoin = 'round';
    context.lineCap = glyph.name === 'D' ? 'butt' : 'round';
    if (glyph.name === 'colon') {
      context.fillStyle = glyph.color;
      context.fill(contours[glyph.name]);
    } else {
      context.strokeStyle = glyph.color;
      context.stroke(contours[glyph.name]);
    }
    context.restore();
  }
  if (state.cursor.visible) {
    context.font = `${state.cursor.fontSize}px ${CONFIG.fontFamily}`;
    context.textAlign = 'center';
    context.textBaseline = 'alphabetic';
    context.fillStyle = state.cursor.color;
    const descent = context.measureText('|').actualBoundingBoxDescent;
    context.fillText('|', state.cursor.x, state.cursor.y - descent, state.cursor.width);
  }
  context.restore();
}
