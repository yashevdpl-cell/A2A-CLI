import React, { useEffect, useRef } from 'react';
import type { ThemeId } from '../types';

interface PlanetSpec {
  name: string;
  orbitFactor: number; // fraction of max solar radius (0..1)
  radius: number;
  speed: number; // rad/sec
  phase: number;
  color: string;
  glow: string;
  hasMoon?: boolean;
  rings?: { inner: number; outer: number; alpha: number; tilt?: number };
  banded?: boolean;
}

interface Star {
  nx: number;
  ny: number;
  r: number;
  baseAlpha: number;
  twinkleSpeed: number;
  phase: number;
}

interface Asteroid {
  orbitJitter: number;
  angle: number;
  speed: number;
  size: number;
  alpha: number;
}

interface AmbientParticlesProps {
  themeId: ThemeId;
}

const PLANETS: readonly PlanetSpec[] = [
  {
    name: 'Mercury',
    orbitFactor: 0.14,
    radius: 2.8,
    speed: 0.72,
    phase: 0.4,
    color: '#B8AEA4',
    glow: 'rgba(184, 174, 164, 0.45)',
  },
  {
    name: 'Venus',
    orbitFactor: 0.21,
    radius: 4.1,
    speed: 0.48,
    phase: 2.1,
    color: '#E9C488',
    glow: 'rgba(233, 196, 136, 0.5)',
  },
  {
    name: 'Earth',
    orbitFactor: 0.30,
    radius: 4.8,
    speed: 0.34,
    phase: 4.2,
    color: '#4DA1F5',
    glow: 'rgba(77, 161, 245, 0.55)',
    hasMoon: true,
  },
  {
    name: 'Mars',
    orbitFactor: 0.39,
    radius: 3.7,
    speed: 0.25,
    phase: 1.3,
    color: '#DF6E46',
    glow: 'rgba(223, 110, 70, 0.5)',
  },
  {
    name: 'Jupiter',
    orbitFactor: 0.58,
    radius: 8.8,
    speed: 0.13,
    phase: 5.1,
    color: '#DDA973',
    glow: 'rgba(221, 169, 115, 0.45)',
    hasMoon: true,
    banded: true,
  },
  {
    name: 'Saturn',
    orbitFactor: 0.73,
    radius: 7.4,
    speed: 0.088,
    phase: 2.75,
    color: '#EAD098',
    glow: 'rgba(234, 208, 152, 0.45)',
    rings: { inner: 1.45, outer: 2.45, alpha: 0.68, tilt: -0.32 },
  },
  {
    name: 'Uranus',
    orbitFactor: 0.86,
    radius: 5.5,
    speed: 0.056,
    phase: 0.9,
    color: '#7AD9E6',
    glow: 'rgba(122, 217, 230, 0.48)',
    rings: { inner: 1.4, outer: 1.82, alpha: 0.36, tilt: 1.15 },
  },
  {
    name: 'Neptune',
    orbitFactor: 0.97,
    radius: 5.2,
    speed: 0.04,
    phase: 3.65,
    color: '#5282ED',
    glow: 'rgba(82, 130, 237, 0.5)',
  },
];

/**
 * Full 8-planet Solar System backdrop synced to active theme contrast.
 * Respects `prefers-reduced-motion`, pauses when tab/panel is hidden, and never captures pointer events.
 */
export const AmbientParticles: React.FC<AmbientParticlesProps> = ({ themeId }) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return;
    if (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      return;
    }

    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext('2d');
    } catch {
      ctx = null;
    }
    if (!ctx) return;

    let rafId = 0;
    let width = window.innerWidth || 1200;
    let height = window.innerHeight || 800;
    const pointer = { x: 0, y: 0, targetX: 0, targetY: 0 };

    const readPalette = () => {
      const st = getComputedStyle(document.documentElement);
      return {
        primary: st.getPropertyValue('--a2a-primary').trim() || '#6E7BF2',
        secondary: st.getPropertyValue('--a2a-secondary').trim() || '#E0A44B',
        accent: st.getPropertyValue('--a2a-accent').trim() || '#94A3B8',
        fg: st.getPropertyValue('--a2a-fg').trim() || '#F3F4F6',
        isDark: document.documentElement.dataset.mode !== 'light',
      };
    };

    let palette = readPalette();

    const resize = () => {
      width = Math.max(320, window.innerWidth || 1200);
      height = Math.max(240, window.innerHeight || 800);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx?.setTransform(dpr, 0, 0, dpr, 0, 0);
      palette = readPalette();
    };

    resize();

    // Deterministic twinkling deep-space stars
    const stars: Star[] = Array.from({ length: 78 }, (_, idx) => {
      const s1 = Math.sin(idx * 12.9898) * 43758.5453;
      const s2 = Math.sin((idx + 31) * 78.233) * 19341.123;
      return {
        nx: s1 - Math.floor(s1),
        ny: s2 - Math.floor(s2),
        r: 0.65 + (idx % 4) * 0.38,
        baseAlpha: 0.18 + (idx % 5) * 0.08,
        twinkleSpeed: 0.9 + (idx % 7) * 0.35,
        phase: idx * 1.17,
      };
    });

    // Main asteroid belt between Mars (0.39) and Jupiter (0.58)
    const asteroids: Asteroid[] = Array.from({ length: 92 }, (_, idx) => {
      const frac = ((idx * 37) % 100) / 100;
      return {
        orbitJitter: 0.455 + (frac - 0.5) * 0.068,
        angle: (idx / 92) * Math.PI * 2 + frac * 0.4,
        speed: 0.165 + (idx % 5) * 0.008,
        size: 0.7 + (idx % 3) * 0.42,
        alpha: 0.25 + (idx % 4) * 0.11,
      };
    });

    const onMove = (e: MouseEvent) => {
      pointer.targetX = ((e.clientX / Math.max(width, 1)) - 0.5) * -18;
      pointer.targetY = ((e.clientY / Math.max(height, 1)) - 0.5) * -12;
    };
    const onLeave = () => {
      pointer.targetX = 0;
      pointer.targetY = 0;
    };

    window.addEventListener('resize', resize);
    window.addEventListener('mousemove', onMove, { passive: true });
    window.addEventListener('mouseleave', onLeave);

    const planeTilt = 0.64; // Elliptical 3D inclination
    const planeRot = -0.14; // Subtle -8deg tilt across screen
    const cosRot = Math.cos(planeRot);
    const sinRot = Math.sin(planeRot);

    const projectOrbit = (cx: number, cy: number, rx: number, ry: number, theta: number) => {
      const lx = Math.cos(theta) * rx;
      const ly = Math.sin(theta) * ry;
      return {
        x: cx + lx * cosRot - ly * sinRot,
        y: cy + lx * sinRot + ly * cosRot,
      };
    };

    const startTime = performance.now();
    let lastFrame = 0;

    const draw = (now: number) => {
      rafId = window.requestAnimationFrame(draw);
      if (document.hidden || now - lastFrame < 24) return;
      lastFrame = now;

      const t = (now - startTime) * 0.001;
      pointer.x += (pointer.targetX - pointer.x) * 0.05;
      pointer.y += (pointer.targetY - pointer.y) * 0.05;

      ctx.clearRect(0, 0, width, height);

      const isDark = palette.isDark;
      const cx = width * 0.5 + pointer.x;
      const cy = height * 0.52 + pointer.y;
      // Scale horizontally by viewport width so resizing terminal height never shrinks the solar system
      const maxRx = Math.max(220, Math.min(width * 0.48, 740));
      const maxRy = maxRx * planeTilt;

      // 1. Background starfield
      for (let i = 0; i < stars.length; i += 1) {
        const st = stars[i];
        const twinkle = 0.55 + 0.45 * Math.sin(t * st.twinkleSpeed + st.phase);
        const sx = st.nx * width + pointer.x * 0.25;
        const sy = st.ny * height + pointer.y * 0.25;
        ctx.save();
        ctx.globalAlpha = st.baseAlpha * twinkle * (isDark ? 0.95 : 0.35);
        ctx.fillStyle = isDark ? palette.fg : palette.accent;
        ctx.beginPath();
        ctx.arc(sx, sy, st.r, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // 2. Subtle periodic shooting comet
      const cometCycle = t % 13;
      if (cometCycle < 2.4) {
        const prog = cometCycle / 2.4;
        const ease = 1 - Math.pow(1 - prog, 2);
        const x0 = width * 0.12;
        const y0 = height * 0.16;
        const x1 = width * 0.82;
        const y1 = height * 0.44;
        const hx = x0 + (x1 - x0) * ease;
        const hy = y0 + (y1 - y0) * ease;
        const tailLen = 90;
        const angle = Math.atan2(y1 - y0, x1 - x0);
        const tx = hx - Math.cos(angle) * tailLen;
        const ty = hy - Math.sin(angle) * tailLen;
        const fade = Math.sin(prog * Math.PI);

        const grad = ctx.createLinearGradient(tx, ty, hx, hy);
        grad.addColorStop(0, 'rgba(255, 255, 255, 0)');
        grad.addColorStop(1, palette.primary);

        ctx.save();
        ctx.globalAlpha = fade * (isDark ? 0.55 : 0.32);
        ctx.strokeStyle = grad;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(tx, ty);
        ctx.lineTo(hx, hy);
        ctx.stroke();

        ctx.fillStyle = palette.fg;
        ctx.beginPath();
        ctx.arc(hx, hy, 1.8, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // 3. Elliptical orbit tracks
      for (let i = 0; i < PLANETS.length; i += 1) {
        const pl = PLANETS[i];
        const rx = maxRx * pl.orbitFactor;
        const ry = maxRy * pl.orbitFactor;
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(planeRot);
        ctx.globalAlpha = isDark ? 0.14 : 0.19;
        ctx.strokeStyle = i % 2 === 0 ? palette.fg : palette.primary;
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      // 4. Asteroid belt between Mars & Jupiter
      ctx.save();
      ctx.fillStyle = isDark ? palette.accent : palette.primary;
      for (let i = 0; i < asteroids.length; i += 1) {
        const ast = asteroids[i];
        const pos = projectOrbit(
          cx,
          cy,
          maxRx * ast.orbitJitter,
          maxRy * ast.orbitJitter,
          ast.angle + t * ast.speed,
        );
        ctx.globalAlpha = ast.alpha * (isDark ? 0.72 : 0.42);
        ctx.beginPath();
        ctx.arc(pos.x, pos.y, ast.size, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();

      // 5. Radiant Sun at center (refined low-glare corona behind frosted cards)
      const sunPulse = 1 + 0.03 * Math.sin(t * 1.4);
      const sunR = Math.max(13, Math.min(20, maxRx * 0.048)) * sunPulse;
      const coronaR = sunR * 2.5;
      const corona = ctx.createRadialGradient(cx, cy, sunR * 0.2, cx, cy, coronaR);
      if (isDark) {
        corona.addColorStop(0, 'rgba(235, 198, 120, 0.42)');
        corona.addColorStop(0.3, 'rgba(218, 146, 54, 0.20)');
        corona.addColorStop(0.65, 'rgba(195, 102, 30, 0.08)');
        corona.addColorStop(1, 'rgba(195, 102, 30, 0)');
      } else {
        corona.addColorStop(0, 'rgba(245, 195, 92, 0.36)');
        corona.addColorStop(0.32, 'rgba(217, 119, 6, 0.18)');
        corona.addColorStop(0.65, 'rgba(217, 119, 6, 0.06)');
        corona.addColorStop(1, 'rgba(217, 119, 6, 0)');
      }

      ctx.save();
      ctx.fillStyle = corona;
      ctx.beginPath();
      ctx.arc(cx, cy, coronaR, 0, Math.PI * 2);
      ctx.fill();

      const coreGrad = ctx.createRadialGradient(
        cx - sunR * 0.25,
        cy - sunR * 0.25,
        sunR * 0.1,
        cx,
        cy,
        sunR,
      );
      coreGrad.addColorStop(0, isDark ? '#EDCA82' : '#F6C453');
      coreGrad.addColorStop(0.65, '#C97F30');
      coreGrad.addColorStop(1, '#985118');

      ctx.globalAlpha = isDark ? 0.58 : 0.55;
      ctx.shadowBlur = isDark ? 10 : 5;
      ctx.shadowColor = 'rgba(218, 146, 54, 0.42)';
      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, sunR, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // 6. Compute planet positions sorted by Y so planets passing "in front" overlap naturally
      const renderList = PLANETS.map((pl) => {
        const theta = pl.phase + t * pl.speed;
        const rx = maxRx * pl.orbitFactor;
        const ry = maxRy * pl.orbitFactor;
        const pos = projectOrbit(cx, cy, rx, ry, theta);
        // Subtle depth scale (+/- 10%) for front/back of tilted orbit
        const depthScale = 0.92 + 0.16 * ((Math.sin(theta) + 1) * 0.5);
        return { pl, theta, rx, ry, pos, depthScale };
      }).sort((a, b) => a.pos.y - b.pos.y);

      for (let i = 0; i < renderList.length; i += 1) {
        const { pl, theta, rx, ry, pos, depthScale } = renderList[i];
        const radius = pl.radius * depthScale;

        // Luminous orbital wake arc behind planet
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(planeRot);
        ctx.globalAlpha = isDark ? 0.34 : 0.28;
        ctx.strokeStyle = pl.color;
        ctx.lineWidth = 1.3;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, ry, 0, theta - 0.42, theta);
        ctx.stroke();
        ctx.restore();

        // Planet rings back/full pass (Saturn & Uranus)
        if (pl.rings) {
          ctx.save();
          ctx.translate(pos.x, pos.y);
          ctx.rotate(pl.rings.tilt ?? -0.32);
          ctx.globalAlpha = pl.rings.alpha * (isDark ? 0.85 : 0.72);
          ctx.strokeStyle = pl.color;
          ctx.lineWidth = Math.max(1.8, radius * 0.48);
          ctx.beginPath();
          ctx.ellipse(
            0,
            0,
            radius * ((pl.rings.inner + pl.rings.outer) * 0.5),
            radius * ((pl.rings.inner + pl.rings.outer) * 0.16),
            0,
            0,
            Math.PI * 2,
          );
          ctx.stroke();
          ctx.restore();
        }

        // Planet sphere with subtle directional sunlight shading
        ctx.save();
        ctx.shadowBlur = isDark ? 12 : 5;
        ctx.shadowColor = pl.glow;
        const pGrad = ctx.createRadialGradient(
          pos.x - radius * 0.32,
          pos.y - radius * 0.32,
          radius * 0.15,
          pos.x,
          pos.y,
          radius,
        );
        pGrad.addColorStop(0, '#FFFFFF');
        pGrad.addColorStop(0.28, pl.color);
        pGrad.addColorStop(1, isDark ? '#181B22' : '#475569');
        ctx.fillStyle = pGrad;
        ctx.beginPath();
        ctx.arc(pos.x, pos.y, radius, 0, Math.PI * 2);
        ctx.fill();

        if (pl.banded) {
          ctx.clip();
          ctx.globalAlpha = 0.26;
          ctx.strokeStyle = '#8C5E35';
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          ctx.moveTo(pos.x - radius, pos.y - radius * 0.22);
          ctx.lineTo(pos.x + radius, pos.y - radius * 0.16);
          ctx.moveTo(pos.x - radius, pos.y + radius * 0.25);
          ctx.lineTo(pos.x + radius, pos.y + radius * 0.3);
          ctx.stroke();
        }
        ctx.restore();

        // Orbiting Moon (Earth / Jupiter Galilean satellite)
        if (pl.hasMoon) {
          const moonOrbit = radius * 2.15;
          const moonAngle = t * (pl.name === 'Earth' ? 1.85 : 1.15) + pl.phase;
          const mx = pos.x + Math.cos(moonAngle) * moonOrbit;
          const my = pos.y + Math.sin(moonAngle) * moonOrbit * 0.58;
          ctx.save();
          ctx.fillStyle = isDark ? '#E2E8F0' : '#475569';
          ctx.globalAlpha = isDark ? 0.85 : 0.72;
          ctx.beginPath();
          ctx.arc(mx, my, Math.max(1.2, radius * 0.26), 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
      }
    };

    rafId = window.requestAnimationFrame(draw);
    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener('resize', resize);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseleave', onLeave);
    };
  }, [themeId]);

  return (
    <>
      <div className="aurora-backdrop" aria-hidden="true">
        <div className="aurora-orb orb-1" />
        <div className="aurora-orb orb-2" />
        <div className="aurora-orb orb-3" />
      </div>
      <canvas
        ref={canvasRef}
        className="particle-canvas"
        data-testid="ambient-particles"
        aria-hidden="true"
      />
    </>
  );
};
