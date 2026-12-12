import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';

export function Layout({children, actions}: {children: ReactNode; actions?: ReactNode}) {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const navigation = useRef<HTMLElement>(null);
  const navigationId = useId();
  const location = useLocation();

  function closeMenu() {
    setOpen(false);
    // Keep keyboard focus out of the collapsed navigation.
    if (navigation.current?.contains(document.activeElement) && toggle.current?.getClientRects().length) {
      toggle.current.focus();
    }
  }

  useEffect(() => { closeMenu(); }, [location.key]);

  return <><header className="site-header" onKeyDown={event => {
    if (event.key === 'Escape' && open) { event.preventDefault(); closeMenu(); }
  }}>
    <div><strong>EntregaHub</strong><br/><small>Portal de entregables</small></div>
    {actions && <>
      <button ref={toggle} className="menu-toggle" type="button" aria-expanded={open}
        aria-controls={navigationId} aria-label={open ? 'Cerrar menú principal' : 'Abrir menú principal'}
        onClick={() => setOpen(value => !value)}>
        <span aria-hidden="true">☰</span> Menú
      </button>
      <nav ref={navigation} id={navigationId} className={`site-navigation${open ? ' is-open' : ''}`}
        aria-label="Principal" onClick={event => {
          if (event.target instanceof Element && event.target.closest('a')) closeMenu();
        }}>{actions}</nav>
    </>}
  </header><main>{children}</main></>;
}
