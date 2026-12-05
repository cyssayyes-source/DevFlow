async (page) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(new URL('/?view=splash', page.url()).href);
  await page.locator('canvas').waitFor();
  return page.evaluate(async () => {
    await document.fonts.ready;
    const { createScene, disposeScene, drawScene, getPhase } = await import('/src/renderer/components/splash/animation.ts');
    const { CYCLE_DURATION } = await import('/src/renderer/components/splash/config.ts');
    const canvas = document.createElement('canvas');
    canvas.width = 2880;
    canvas.height = 1800;
    canvas.style.cssText = 'position:fixed;inset:0;width:1440px;height:900px;background:#F1F2F4';
    document.body.append(canvas);
    const context = canvas.getContext('2d');
    context.setTransform(2, 0, 0, 2, 0, 0);
    const scene = createScene(1440, 900, 2);
    const results = Object.fromEntries(['FLOW', 'CONVERGE', 'HOLD', 'DISPERSE'].map((phase) => [phase, { draw: [], interval: [] }]));
    let start;
    let previous;
    let previousPhase;
    try {
      await new Promise((resolve) => {
        const tick = (time) => {
          start ??= time;
          const elapsed = time - start;
          if (previous !== undefined) results[previousPhase].interval.push(time - previous);
          if (elapsed >= CYCLE_DURATION * 2) { resolve(); return; }
          const phase = getPhase(elapsed).phase;
          const before = performance.now();
          drawScene(context, scene, elapsed);
          results[phase].draw.push(performance.now() - before);
          previous = time;
          previousPhase = phase;
          requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      });
      const summarize = (samples) => {
        samples.sort((a, b) => a - b);
        return { count: samples.length, median: samples[Math.floor(samples.length * 0.5)], p95: samples[Math.floor(samples.length * 0.95)], max: samples.at(-1), over25ms: samples.filter((value) => value > 25).length };
      };
      return Object.fromEntries(Object.entries(results).map(([phase, { draw, interval }]) => [phase, { draw: summarize(draw), interval: summarize(interval) }]));
    } finally {
      disposeScene(scene);
      canvas.width = 0;
      canvas.height = 0;
      canvas.remove();
    }
  });
}
