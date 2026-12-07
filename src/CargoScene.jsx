import { Component, lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import './cargo.css';

const CargoWebGL = lazy(() => import('./CargoWebGL.jsx'));
const still = '/models/AISSISTLY-container.webp';

class SceneBoundary extends Component {
  state = { unavailable: false };
  static getDerivedStateFromError() { return { unavailable: true }; }
  componentDidCatch() { this.props.onFail(); }
  render() { return this.state.unavailable ? null : this.props.children; }
}

export default function CargoScene() {
  const root = useRef(null);
  const pointer = useRef({ x: 0, y: 0 });
  const [visible, setVisible] = useState(false);
  const [motion, setMotion] = useState(false);
  const [initialized, setInitialized] = useState(false);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const onReady = useCallback(() => setReady(true), []);
  const onFail = useCallback(() => { setFailed(true); setReady(false); }, []);

  useEffect(() => {
    const preference = matchMedia('(prefers-reduced-motion: reduce)');
    const updateMotion = () => {
      const allowed = !preference.matches && !navigator.connection?.saveData;
      setMotion(allowed);
      if (!allowed) setReady(false);
    };
    updateMotion();
    preference.addEventListener('change', updateMotion);
    let inView = false;
    const updateVisibility = () => setVisible(inView && !document.hidden);
    const observer = new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting;
      if (inView) setInitialized(true);
      updateVisibility();
    });
    observer.observe(root.current);
    document.addEventListener('visibilitychange', updateVisibility);
    return () => {
      observer.disconnect();
      document.removeEventListener('visibilitychange', updateVisibility);
      preference.removeEventListener('change', updateMotion);
    };
  }, []);

  function move(event) {
    if (event.pointerType === 'touch') return;
    const rect = root.current.getBoundingClientRect();
    pointer.current.x = 2 * (event.clientX - rect.left) / rect.width - 1;
    pointer.current.y = 2 * (event.clientY - rect.top) / rect.height - 1;
  }

  return (
    <div ref={root} className="cargo-scene" role="img"
      aria-label="Orange AI/SSISTLY shipping container with corrugated steel panels and locking doors"
      onPointerMove={move} onPointerLeave={() => { pointer.current = { x: 0, y: 0 }; }}>
      <div className="cargo-floor" aria-hidden="true" />
      <div className="cargo-shadow" aria-hidden="true" />
      <img src={still} className={'cargo-still' + (ready ? ' cargo-still-hidden' : '')}
        alt="" width="950" height="595" draggable="false" fetchPriority="high" />
      {initialized && motion && !failed && <div className={'cargo-live' + (ready ? ' cargo-live-ready' : '')}>
        <SceneBoundary onFail={onFail}>
          <Suspense fallback={null}>
            <CargoWebGL visible={visible} pointer={pointer} onReady={onReady} onFail={onFail} />
          </Suspense>
        </SceneBoundary>
      </div>}
    </div>
  );
}
