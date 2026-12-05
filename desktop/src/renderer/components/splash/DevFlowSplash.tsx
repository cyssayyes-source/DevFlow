import { useEffect, useRef } from 'react';
import { createScene, disposeScene, drawScene, type Scene } from './animation';
import { CONFIG, CYCLE_DURATION } from './config';
import './DevFlowSplash.css';

export { CONFIG } from './config';

export interface DevFlowSplashProps {
  className?: string;
  label?: string;
  onComplete?: () => void;
}

export function DevFlowSplash({ className = '', label = 'DevFlow is starting', onComplete }: DevFlowSplashProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const completion = useRef(onComplete);
  completion.current = onComplete;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext('2d');
    if (!context) { completion.current?.(); return; }
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let scene: Scene | undefined;
    let frame = 0;
    let elapsed = 0;
    let previousTime: number | undefined;
    let disposed = false;
    let completed = false;
    let reducedMotionTimer: number | undefined;
    let pixelRatio = 0;
    let resolution: MediaQueryList | undefined;

    const render = () => {
      if (scene) canvas.dataset.phase = drawScene(context, scene, elapsed, motion.matches);
    };

    const resize = () => {
      if (disposed) return;
      const { width, height } = canvas.getBoundingClientRect();
      if (width <= 0 || height <= 0) return;
      const dpr = window.devicePixelRatio || 1;
      if (scene?.width === width && scene.height === height && pixelRatio === dpr) return;
      pixelRatio = dpr;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (scene) disposeScene(scene);
      scene = createScene(width, height, dpr);
      render();
    };

    const tick = (time: number) => {
      if (disposed || completed || document.hidden || motion.matches) return;
      if (previousTime !== undefined) elapsed += time - previousTime;
      previousTime = time;
      if (completion.current && elapsed >= CYCLE_DURATION) {
        completed = true;
        completion.current();
        return;
      }
      render();
      frame = window.requestAnimationFrame(tick);
    };

    const restart = () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(reducedMotionTimer);
      previousTime = undefined;
      if (completed) return;
      render();
      if (!document.hidden && !motion.matches) frame = window.requestAnimationFrame(tick);
      else if (!document.hidden && motion.matches && completion.current) {
        reducedMotionTimer = window.setTimeout(() => { completed = true; completion.current?.(); }, 300);
      }
    };

    const watchResolution = () => {
      resolution?.removeEventListener('change', watchResolution);
      resolution = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`);
      resolution.addEventListener('change', watchResolution);
      resize();
    };

    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    window.addEventListener('resize', resize);
    document.addEventListener('visibilitychange', restart);
    motion.addEventListener('change', restart);
    watchResolution();
    restart();
    void document.fonts.ready.then(() => {
      if (disposed) return;
      if (scene) disposeScene(scene);
      scene = undefined;
      resize();
    });

    return () => {
      disposed = true;
      window.cancelAnimationFrame(frame);
      window.clearTimeout(reducedMotionTimer);
      observer.disconnect();
      window.removeEventListener('resize', resize);
      document.removeEventListener('visibilitychange', restart);
      motion.removeEventListener('change', restart);
      resolution?.removeEventListener('change', watchResolution);
      if (scene) disposeScene(scene);
      scene = undefined;
      canvas.width = 0;
      canvas.height = 0;
    };
  }, []);

  return (
    <div className={`devflow-splash ${className}`} role="img" aria-label={label} style={{ backgroundColor: CONFIG.colors.background }}>
      <canvas ref={canvasRef} aria-hidden="true" />
    </div>
  );
}
