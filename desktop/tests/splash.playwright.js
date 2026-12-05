async (page) => {
  const assert = (condition, message) => {
    if (!condition) throw new Error(message);
  };
  const errors = [];
  const onError = (error) => errors.push(error.message);
  page.on('pageerror', onError);
  const baseURL = new URL('/?view=splash', page.url()).href;
  await page.clock.install();
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 1000);
  await page.addInitScript(() => {
    const pending = new Set();
    const request = window.requestAnimationFrame.bind(window);
    const cancel = window.cancelAnimationFrame.bind(window);
    window.requestAnimationFrame = (callback) => {
      const id = request((time) => { pending.delete(id); callback(time); });
      pending.add(id);
      return id;
    };
    window.cancelAnimationFrame = (id) => { pending.delete(id); cancel(id); };
    window.__pendingSplashFrames = pending;
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(baseURL);
  await page.evaluate(() => import('/src/renderer/components/splash/DevFlowSplash.tsx'));
  await page.clock.runFor(500);
  await page.locator('canvas').waitFor();

  const timeline = [];
  for (const [delta, phase, name] of [
    [1000, 'FLOW', 'desktop-flow'],
    [1400, 'CONVERGE', 'desktop-converge'],
    [1800, 'HOLD', 'desktop-hold'],
    [2500, 'DISPERSE', 'desktop-disperse'],
    [900, 'FLOW', 'desktop-next-flow'],
  ]) {
    await page.clock.runFor(delta);
    const actual = await page.locator('canvas').getAttribute('data-phase');
    assert(actual === phase, `Expected ${phase}, got ${actual}`);
    timeline.push(actual);
    await page.screenshot({ path: `output/playwright/${name}.png` });
  }

  const geometry = await page.evaluate(async () => {
    const { createScene, drawScene, getPhase, convergeDistance, disperseDistance, streamPosition, convergePosition, dispersePosition, trackPosition, backgroundPosition } = await import('/src/renderer/components/splash/animation.ts');
    const { CONFIG, CYCLE_DURATION } = await import('/src/renderer/components/splash/config.ts');
    const { LANGUAGES, codeGlyphs } = await import('/src/renderer/components/splash/languages.ts');
    const { getTerminalState, getMarkMetrics } = await import('/src/renderer/components/splash/terminalMark.ts');
    const check = (condition, message) => { if (!condition) throw new Error(message); };
    const near = (actual, expected) => Math.abs(actual - expected) < 0.0001;
    check(LANGUAGES.map(({ id }) => id).join(',') === 'c,cpp,java,go,python,typescript,rust', 'Language order changed');
    for (const language of LANGUAGES) {
      const source = `${language.source}    `;
      const glyphs = codeGlyphs(source, language.id);
      check(glyphs.map(({ character }) => character).join('') === source, `${language.name}: source characters changed`);
      check(new Set(glyphs.map(({ color }) => color)).size >= 2, `${language.name}: no syntax colors`);
    }
    const punctuation = 'const value = "<&>";  /* keep spaces */';
    check(codeGlyphs(punctuation, 'typescript').map(({ character }) => character).join('') === punctuation, 'HTML entities or spaces changed');
    check(CONFIG.colors.background === '#F1F2F4', 'Expected the light background');
    check(getComputedStyle(document.querySelector('.devflow-splash')).backgroundColor === 'rgb(241, 242, 244)', 'Rendered background is not light gray');
    const results = [];
    for (const [width, height] of [[1440, 900], [390, 844], [320, 568], [2560, 1080], [640, 360], [280, 320], [320, 200]]) {
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      const context = canvas.getContext('2d', { willReadFrequently: true });
      let scene;
      try {
        scene = createScene(width, height);
      } catch (error) {
        throw new Error(`Scene creation failed at ${width}x${height}: ${error.message}`);
      }
      drawScene(context, scene, 4200);
      check(scene.targets.length > 100, `Insufficient logo samples at ${width}`);
      check(scene.assignments.size === scene.targets.length, `Unfilled logo cells or hidden gap assignments at ${width}`);
      check([...scene.assignments.values()].every(({ target }) => target.ink), 'A stream assigns an unoccupied logo cell');
      check(new Set(scene.targets.map(({ x, y }) => `${x},${y}`)).size === scene.targets.length, 'Duplicate target');
      check(scene.targets.every(({ x, y }) => x > scene.stepX && x < width - scene.stepX && y > scene.stepY && y < height - scene.stepY), 'Logo overflow');
      for (const track of scene.tracks) {
        const language = LANGUAGES[track.language];
        const source = codeGlyphs(`${language.source}    `, language.id);
        check(scene.particles.filter((particle) => particle.track === track).every((particle) => {
          const expected = source[Math.round(particle.distance / track.spacing) % source.length];
          return particle.character === expected.character && particle.color === expected.color;
        }), `${language.name}: track does not contain its own highlighted source`);
      }
      const letters = Array.from({ length: 7 }, () => new Set());
      context.font = `${scene.logoFontSize}px ${CONFIG.fontFamily}`;
      for (const assignment of scene.assignments.values()) {
        const { particle, target } = assignment;
        check(target.letter === particle.track.language, `Wrong language in letter ${target.letter}`);
        letters[target.letter].add(LANGUAGES[particle.track.language].id);
        const metrics = context.measureText(assignment.particle.character);
        check(metrics.width <= scene.stepX, 'Glyph wider than cell');
        check(metrics.actualBoundingBoxAscent + metrics.actualBoundingBoxDescent <= scene.stepY, 'Glyph taller than cell');
        const entrance = convergePosition(assignment, 0);
        const flowEnd = trackPosition(particle, CONFIG.durations.flow);
        check(near(entrance.x, flowEnd.x) && near(entrance.y, flowEnd.y), 'Stream entry misses the preceding FLOW position');
        const settled = convergePosition(assignment, 1);
        const departure = dispersePosition(assignment, 0);
        check(near(settled.x, target.x) && near(settled.y, target.y), 'Character does not settle on its target');
        check(near(departure.x, target.x) && near(departure.y, target.y), 'Character departs from the wrong target');
        const final = dispersePosition(assignment, 1);
        const expected = trackPosition(assignment.particle, CYCLE_DURATION);
        check(Math.hypot(final.x - expected.x, final.y - expected.y) < 0.0001, 'Disperse endpoint misses the flow');
        const before = dispersePosition(assignment, 1 - 0.000001);
        const dt = CONFIG.durations.disperse / 1000 * 0.000001;
        const track = assignment.particle.track;
        check(Math.abs((final.x - before.x) / dt - track.dx * track.speed) < 0.2, 'Disperse horizontal velocity jumps');
        check(Math.abs((final.y - before.y) / dt - track.dy * track.speed) < 0.2, 'Disperse vertical velocity jumps');
      }
      check(letters.every((ids, index) => ids.size === 1 && ids.has(LANGUAGES[index].id)), 'Not all seven letters have their own language');
      const unassigned = scene.particles.filter(({ id }) => !scene.assignments.has(id));
      const offscreen = ({ x, y }) => x < -32 || x > width + 32 || y < -32 || y > height + 32;
      for (const particle of unassigned) {
        check(offscreen(backgroundPosition(particle, 3600)), 'Background stream remains inside the viewport during HOLD');
        check(offscreen(backgroundPosition(particle, 6100)), 'Background stream appears inside the viewport at DISPERSE start');
        const end = backgroundPosition(particle, CYCLE_DURATION, { phase: 'DISPERSE', progress: 1, cycle: 0 });
        const expected = trackPosition(particle, CYCLE_DURATION);
        check(near(end.x, expected.x) && near(end.y, expected.y), 'Returning background stream misses its track');
      }
      check(scene.streams.length === scene.tracks.length, 'A track does not own exactly one continuous stream');
      check(new Set(scene.streams.map(({ track }) => track)).size === scene.tracks.length, 'A track owns multiple independent streams');
      for (const stream of scene.streams) {
        const assignments = [...scene.assignments.values()].filter((assignment) => assignment.stream === stream).sort((a, b) => a.startDistance - b.startDistance);
        const track = stream.track;
        const language = track.language;
        check(assignments.length === stream.targets.length && assignments.length > 0, 'A continuous stream has missing assignments');
        check(assignments.every(({ target, particle }) => target.letter === language && particle.track === track), 'A stream mixes languages or tracks');
        check(stream.points.every((point, index) => Number.isFinite(point.x) && Number.isFinite(point.y) && (!index || point.distance > stream.points[index - 1].distance)), 'Stream path is not continuously parameterized');
        assignments.forEach((assignment, index) => {
          check(assignment.target === stream.targets[index] && near(assignment.targetDistance, stream.targetDistances[index]), 'Character order does not follow the target route');
          check(assignment.startDistance < assignment.targetDistance && assignment.targetDistance < assignment.endDistance, 'A character reverses its travel between phases');
        });
        for (let index = 1; index < assignments.length; index++) {
          const previous = assignments[index - 1];
          const current = assignments[index];
          check(current.startDistance > previous.startDistance && current.targetDistance > previous.targetDistance && current.endDistance > previous.endDistance, 'A stream changes character order between phases');
          const distance = ((current.particle.distance - previous.particle.distance) * Math.sign(track.speed) + track.length) % track.length;
          check(near(distance, track.spacing), 'Source character order does not follow track direction');
        }
        for (const [distanceAt, positionAt, name] of [[convergeDistance, convergePosition, 'CONVERGE'], [disperseDistance, dispersePosition, 'DISPERSE']]) {
          let previousDistances;
          for (let sample = 0; sample <= 40; sample++) {
            const progress = sample / 40;
            const distances = assignments.map((assignment) => distanceAt(assignment, progress));
            assignments.forEach((assignment, index) => {
              const distance = distances[index];
              const actual = positionAt(assignment, progress);
              const expected = streamPosition(stream, distance);
              check(Number.isFinite(actual.x) && Number.isFinite(actual.y) && near(actual.x, expected.x) && near(actual.y, expected.y), `${name}: character leaves its continuous stream`);
              check(!index || distance > distances[index - 1], `${name}: characters overtake one another`);
              check(!previousDistances || distance >= previousDistances[index], `${name}: a character travels backward`);
            });
            previousDistances = distances;
          }
        }
      }
      check(new Set([...scene.assignments.values()].filter(({ target, particle }) => target.ink && particle.character.trim()).map(({ particle }) => particle.color)).size >= 3, 'Logo lost syntax highlighting');
      const markMetrics = getMarkMetrics(width);
      const square = getTerminalState(scene, 'FLOW', 0, 0);
      const inline = getTerminalState(scene, 'HOLD', 0, 0);
      const [d, colon, backslash, chevron] = square.glyphs;
      check(square.glyphs.map(({ name }) => name).join(',') === 'D,colon,backslash,chevron', 'Terminal contours changed');
      check(near(d.x, backslash.x) && near(colon.x, chevron.x) && near(d.y, colon.y) && near(backslash.y, chevron.y), 'FLOW mark is not a 2 by 2 arrangement');
      check(d.x < colon.x && d.y < backslash.y && near(colon.x - d.x, backslash.y - d.y), 'Square mark spacing is incorrect');
      check(near(d.scale, markMetrics.squareSize / 128), 'Square mark scale is incorrect');
      check(inline.glyphs.every(({ y, x }, index) => near(y, inline.glyphs[0].y) && x < scene.wordBounds.left && (!index || x > inline.glyphs[index - 1].x)), 'HOLD mark is not arranged inline to the left');
      check(inline.cursor.x > scene.wordBounds.right, 'Cursor is not to the right of the word');
      check(near(markMetrics.inlineScale, width < CONFIG.logo.compactBreakpoint ? 0.62 : 1.55), 'Unexpected terminal inline scale');
      check(near(inline.cursor.y, scene.wordBounds.bottom), 'Cursor does not align with the word bottom');
      check(near(CONFIG.terminal.glyphWidthRatio, 1), 'Terminal glyphs are horizontally compressed');
      for (const phase of ['FLOW', 'CONVERGE', 'HOLD', 'DISPERSE']) {
        for (const progress of [0, 0.25, 0.5, 0.75, 1]) {
          const state = getTerminalState(scene, phase, progress, 0);
          check(state.glyphs.every(({ scale, widthRatio }) => near(scale, markMetrics.inlineScale) && near(widthRatio, CONFIG.terminal.glyphWidthRatio)), 'Terminal glyphs resize during movement');
        }
      }
      const sameMark = (actual, expected) => actual.glyphs.every((glyph, index) => near(glyph.x, expected.glyphs[index].x) && near(glyph.y, expected.glyphs[index].y) && near(glyph.scale, expected.glyphs[index].scale));
      check(sameMark(getTerminalState(scene, 'CONVERGE', 0, 2200), square), 'Terminal convergence does not start at the square');
      check([0.3, 0.5, 1].every((progress) => sameMark(getTerminalState(scene, 'CONVERGE', progress, 2200), inline)), 'Terminal does not reach the left within the first 30% of convergence');
      check([0, 0.25, 0.5].every((progress) => sameMark(getTerminalState(scene, 'DISPERSE', progress, 6100), inline)), 'Terminal returns before the final half of disperse');
      check(sameMark(getTerminalState(scene, 'DISPERSE', 1, 7300), square), 'Terminal does not return to the centered square');
      const on = getTerminalState(scene, 'HOLD', 0, 0).cursor.visible;
      const off = getTerminalState(scene, 'HOLD', 0, CONFIG.terminal.cursorBlinkMs).cursor.visible;
      check(on && !off && getTerminalState(scene, 'HOLD', 0, CONFIG.terminal.cursorBlinkMs * 2).cursor.visible, 'Cursor does not blink on schedule');
      check(!square.cursor.visible, 'Cursor is visible during FLOW');
      check([0, CONFIG.terminal.cursorBlinkMs, CYCLE_DURATION].every((elapsed) => getTerminalState(scene, 'HOLD', 0, elapsed, true).cursor.visible), 'Reduced motion cursor is not steady');
      const contourBounds = { D: [-20.5, 20.5, -22.5, 22.5], colon: [-5, 5, -15, 15], backslash: [-17.5, 17.5, -20.5, 20.5], chevron: [-17.5, 17.5, -20.5, 20.5] };
      for (const state of [square, inline]) {
        for (const glyph of state.glyphs) {
          const [left, right, top, bottom] = contourBounds[glyph.name];
          check(glyph.x + left * glyph.scale * glyph.widthRatio >= 0 && glyph.x + right * glyph.scale * glyph.widthRatio <= width && glyph.y + top * glyph.scale >= 0 && glyph.y + bottom * glyph.scale <= height, 'Terminal mark clips the viewport');
        }
      }
      check(scene.wordBounds.left - markMetrics.gap - markMetrics.inlineWidth >= 0 && inline.cursor.x + inline.cursor.width / 2 <= width, 'Full composition overflows a small screen');
      const cursorRegion = (index) => {
        const pixel = Math.floor(index / 4);
        const x = pixel % width;
        const y = Math.floor(pixel / width);
        return Math.abs(x - inline.cursor.x) <= inline.cursor.width / 2 + 2 && Math.abs(y - inline.cursor.y) <= inline.cursor.fontSize + 2;
      };
      const pixels = () => context.getImageData(0, 0, width, height).data;
      const hold = pixels();
      check(hold.some((value, index) => index % 4 === 3 && value > 0), 'Blank logo');
      context.fillStyle = '#ff0000';
      context.fillRect(0, 0, width, height);
      drawScene(context, scene, 4200);
      check(pixels().every((value, index) => Math.abs(value - hold[index]) <= 1), 'Previous frame was not fully cleared');
      drawScene(context, scene, 4000);
      const earlyHold = pixels();
      drawScene(context, scene, 4500);
      const lateHold = pixels();
      check(lateHold.every((value, index) => cursorRegion(index) || Math.abs(value - earlyHold[index]) <= 1), 'HOLD moves before mutation interval outside the cursor');
      let cursorBottom = -1;
      for (let index = 3; index < lateHold.length; index += 4) {
        if (cursorRegion(index) && Math.abs(lateHold[index] - earlyHold[index]) > 5) {
          cursorBottom = Math.max(cursorBottom, Math.floor(index / 4 / width));
        }
      }
      check(Math.abs(cursorBottom + 1 - scene.wordBounds.bottom) <= 1, 'Rendered cursor bottom is not aligned with DevFlow');

      let maximumSeamDifference = 0;
      for (const boundary of [2200, 3600, 6100, CYCLE_DURATION, CYCLE_DURATION * 2]) {
        drawScene(context, scene, boundary - 0.00001);
        const before = pixels();
        drawScene(context, scene, boundary);
        const after = pixels();
        let differences = 0;
        for (let index = 0; index < before.length; index += 4) {
          if (cursorRegion(index)) continue;
          if (Math.abs(before[index + 3] - after[index + 3]) > 5) differences++;
        }
        const fraction = differences / (width * height);
        maximumSeamDifference = Math.max(maximumSeamDifference, fraction);
        check(fraction < 0.001, `Visible discontinuity at ${width}px / ${boundary}ms: ${fraction}`);
      }
      results.push({ width, height, targets: scene.targets.length, streams: scene.streams.length, languages: letters.map((ids) => [...ids][0]), unassigned: unassigned.length, maximumSeamDifference });
    }
    check(getPhase(CYCLE_DURATION).phase === 'FLOW' && getPhase(CYCLE_DURATION).cycle === 1, 'Cycle does not restart');
    check(CONFIG.tracks.count === 12, 'Unexpected track count');
    return results;
  });

  const pending = () => page.evaluate(() => window.__pendingSplashFrames.size);
  assert(await pending() === 1, 'StrictMode left duplicate animation loops');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.clock.runFor(50);
  assert(await pending() === 0, 'Reduced motion still schedules frames');
  const staticFrame = await page.locator('canvas').evaluate((canvas) => canvas.toDataURL());
  await page.clock.runFor(8000);
  assert(await page.locator('canvas').evaluate((canvas) => canvas.toDataURL()) === staticFrame, 'Reduced motion is not static');
  assert(await page.locator('canvas').getAttribute('data-phase') === 'HOLD', 'Reduced motion does not show the logo');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.clock.runFor(50);
  assert(await pending() === 1, 'Motion preference did not restart one animation loop');

  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  assert(await pending() === 0, 'Hidden page still schedules frames');
  const hiddenFrame = await page.locator('canvas').evaluate((canvas) => canvas.toDataURL());
  await page.clock.runFor(10000);
  await page.evaluate(() => {
    delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  assert(await page.locator('canvas').evaluate((canvas) => canvas.toDataURL()) === hiddenFrame, 'Visibility resume jumped in time');
  assert(await pending() === 1, 'Visibility resume did not schedule exactly one frame');

  // Mount a second real component, then verify its cleanup without exposing app internals.
  await page.evaluate(async () => {
    const react = await import('/node_modules/.vite/deps/react.js');
    const reactDOM = await import('/node_modules/.vite/deps/react-dom_client.js');
    const createElement = react.createElement ?? react.default.createElement;
    const createRoot = reactDOM.createRoot ?? reactDOM.default.createRoot;
    const { DevFlowSplash } = await import('/src/renderer/components/splash/DevFlowSplash.tsx');
    const drawImage = CanvasRenderingContext2D.prototype.drawImage;
    const atlases = new Set();
    CanvasRenderingContext2D.prototype.drawImage = function (source, ...args) {
      if (this.canvas === window.__splashTestElement?.querySelector('canvas')) atlases.add(source);
      return drawImage.call(this, source, ...args);
    };
    window.__splashTestAtlases = atlases;
    window.__splashOriginalDrawImage = drawImage;
    const element = document.createElement('div');
    element.style.cssText = 'width:800px;height:500px;position:fixed;inset:0';
    document.body.append(element);
    window.__splashTestRoot = createRoot(element);
    window.__splashTestElement = element;
    window.__splashTestRoot.render(createElement(DevFlowSplash));
  });
  await page.locator('canvas').nth(1).waitFor();
  await page.clock.runFor(100);
  assert(await pending() === 2, 'Second mount did not schedule exactly one frame');
  await page.evaluate(() => {
    window.__splashTestRoot.unmount();
    const atlases = [...window.__splashTestAtlases];
    CanvasRenderingContext2D.prototype.drawImage = window.__splashOriginalDrawImage;
    if (!atlases.length || atlases.some((atlas) => atlas.width !== 0 || atlas.height !== 0)) {
      throw new Error('Unmount retained an atlas pixel buffer');
    }
    window.__splashTestElement.remove();
    delete window.__splashTestAtlases;
    delete window.__splashOriginalDrawImage;
    delete window.__splashTestRoot;
    delete window.__splashTestElement;
  });
  assert(await pending() === 1, 'Unmount leaked an animation frame');

  const deviceChecks = [];
  for (const [name, width, height, dpr] of [['mobile', 390, 844, 3], ['desktop-retina', 1440, 900, 2]]) {
    const browserContext = await page.context().browser().newContext({ viewport: { width, height }, deviceScaleFactor: dpr });
    try {
      const devicePage = await browserContext.newPage();
      devicePage.on('pageerror', onError);
      await devicePage.clock.install();
      await devicePage.goto(baseURL);
      await devicePage.clock.pauseAt((await devicePage.evaluate(() => Date.now())) + 1000);
      await devicePage.reload();
      await devicePage.evaluate(() => import('/src/renderer/components/splash/DevFlowSplash.tsx'));
      await devicePage.clock.runFor(500);
      await devicePage.locator('canvas').waitFor();
      await devicePage.clock.runFor(4200);
      const dimensions = await devicePage.locator('canvas').evaluate((canvas) => ({
        width: canvas.width,
        height: canvas.height,
        scrollWidth: document.body.scrollWidth,
        visible: canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data.some((value, index) => index % 4 === 3 && value > 0),
      }));
      assert(dimensions.width === width * dpr && dimensions.height === height * dpr, `${name}: incorrect DPR`);
      assert(dimensions.scrollWidth === width && dimensions.visible, `${name}: blank or overflowing canvas`);
      await devicePage.screenshot({ path: `output/playwright/${name}-hold.png` });
      await devicePage.setViewportSize({ width: width - 40, height: height - 40 });
      await devicePage.clock.runFor(100);
      const resized = await devicePage.locator('canvas').evaluate((canvas) => [canvas.width, canvas.height]);
      assert(resized[0] === (width - 40) * dpr && resized[1] === (height - 40) * dpr, `${name}: resize failed`);
      deviceChecks.push({ name, dpr, dimensions, resized });
    } finally {
      await browserContext.close();
    }
  }
  assert(errors.length === 0, `Browser errors: ${errors.join('; ')}`);
  page.off('pageerror', onError);
  return { timeline, geometry, deviceChecks, errors };
}
