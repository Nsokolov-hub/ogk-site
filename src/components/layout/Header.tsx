'use client';

import { useEffect, useRef, useState } from 'react';
import Image from 'next/image';
import { ChevronDown, Home, LayoutGrid, Menu, Package, Phone, Search, X } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import type { SiteSettings } from '@/types/settings';
import type { MenuSection } from '@/lib/site-menu';
import { CartDrawer } from '@/components/rfq/CartDrawer';
import { Link, usePathname } from '@/i18n/navigation';
import { track } from '@/lib/analytics';
import { cn } from '@/lib/cn';
import { selectRfqCount, useRfqStore } from '@/lib/rfq-store';
import { CartButton } from './CartButton';
import { HeaderSearch } from './HeaderSearch';
import { MobileMenu } from './MobileMenu';
import { SiteMenu } from './SiteMenu';
import { isActivePath } from './navigation';

const iconButton = 'inline-grid size-9 shrink-0 place-items-center rounded-full text-text-secondary transition-colors hover:bg-surface-strong hover:text-text lg:size-10';

export function Header({ settings, menu }: { settings: SiteSettings; menu: MenuSection[] }) {
  const t = useTranslations('header');
  const locale = useLocale();
  const pathname = usePathname();
  const [menuOpen, setMenuOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const menuBtnRef = useRef<HTMLButtonElement>(null);
  const searchBtnRef = useRef<HTMLButtonElement>(null);
  const mobileBtnRef = useRef<HTMLButtonElement>(null);
  const count = useRfqStore(selectRfqCount);
  const hydrated = useRfqStore((s) => s.hydrated);
  const visibleCount = hydrated ? count : 0;

  const desktopLinks = [
    { href: '/catalog/', label: t('catalog') },
    { href: '/brands/', label: t('brands') },
    { href: '/services/', label: t('services') },
    { href: '/solutions/', label: t('solutions') },
    { href: '/about/', label: t('about') },
  ];
  const mobileLinks = [
    { href: '/', label: t('homeShort'), icon: Home },
    { href: '/catalog/', label: t('catalog'), icon: LayoutGrid },
    { href: '/search/', label: t('search'), icon: Search },
    { href: '/rfq/', label: t('quote'), icon: Package },
  ];

  useEffect(() => {
    setMenuOpen(false);
    setSearchOpen(false);
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 1024px)');
    function onBreakpoint(event: MediaQueryListEvent) {
      if (event.matches) setMobileOpen(false);
      else {
        setMenuOpen(false);
        setSearchOpen(false);
      }
    }
    desktop.addEventListener('change', onBreakpoint);
    return () => desktop.removeEventListener('change', onBreakpoint);
  }, []);

  useEffect(() => {
    if (!menuOpen && !searchOpen) return;
    function onKey(event: KeyboardEvent) {
      if (event.key !== 'Escape') return;
      if (menuOpen) menuBtnRef.current?.focus();
      if (searchOpen) searchBtnRef.current?.focus();
      setMenuOpen(false);
      setSearchOpen(false);
    }
    function onPointer(event: PointerEvent) {
      if (wrapRef.current?.contains(event.target as Node)) return;
      setMenuOpen(false);
      setSearchOpen(false);
    }
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onPointer);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onPointer);
    };
  }, [menuOpen, searchOpen]);

  return (
    <>
      <header className="fixed inset-x-0 top-3 z-[100] px-3 sm:px-4">
        <div ref={wrapRef} className="relative mx-auto max-w-6xl">
          <div className="flex min-h-[58px] items-center gap-1 rounded-pill border border-border bg-base/95 px-2 py-1 backdrop-blur-md sm:gap-2 sm:px-3">
            <Link href="/" aria-label={t('home')} className="shrink-0 rounded-sm px-1">
              <Image src={locale === 'en' ? '/images/brand/logo-eng.svg' : '/images/brand/logo.svg'} alt="" width={132} height={46} unoptimized priority className="h-6 w-auto sm:h-8 lg:h-9" />
            </Link>

            <nav aria-label={t('mainNav')} className="ml-auto hidden items-center lg:flex">
              {desktopLinks.map((item) => (
                <Link key={item.href} href={item.href} onClick={() => setMenuOpen(false)} aria-current={isActivePath(pathname, item.href) ? 'page' : undefined} className={cn('rounded-pill px-2.5 py-2 text-small font-medium whitespace-nowrap hover:text-text xl:px-3', isActivePath(pathname, item.href) ? 'text-text' : 'text-text-secondary')}>
                  {item.label}
                </Link>
              ))}
              <button ref={menuBtnRef} type="button" aria-label={t('openMenu')} aria-expanded={menuOpen} aria-controls="site-menu" className={cn(iconButton, menuOpen && 'bg-surface-strong text-accent')} onClick={() => { setMenuOpen((open) => !open); setSearchOpen(false); }}>
                <ChevronDown aria-hidden size={18} className={menuOpen ? 'rotate-180' : ''} />
              </button>
            </nav>

            <div className="ml-auto flex min-w-0 items-center gap-0.5 sm:gap-1 lg:ml-0">
              <a href={`mailto:${settings.emails.order}`} aria-label={settings.emails.order} onClick={() => track('click_email', { place: 'header' })} className="min-w-0 rounded-sm px-0.5 py-3 text-[11px] leading-tight font-medium text-text-secondary hover:text-accent sm:px-1 sm:text-caption">
                {settings.emails.order}
              </a>
              <a href={settings.phone.href} onClick={() => track('click_phone', { place: 'header' })} aria-label={t('phoneLabel', { phone: settings.phone.display })} className={iconButton}>
                <Phone aria-hidden size={17} />
              </a>
              <button ref={searchBtnRef} type="button" aria-label={searchOpen ? t('closeSearch') : t('openSearch')} aria-expanded={searchOpen} aria-controls="site-search" onClick={() => { setSearchOpen((open) => !open); setMenuOpen(false); }} className={cn(iconButton, 'hidden lg:inline-grid')}>
                {searchOpen ? <X aria-hidden size={19} /> : <Search aria-hidden size={19} />}
              </button>
              <CartButton className="size-9 text-text-secondary lg:size-10" />
              <Link href="/rfq/" className="ml-1 hidden min-h-10 shrink-0 items-center justify-center rounded-pill bg-accent px-3 text-small font-semibold whitespace-nowrap text-text-on-accent hover:bg-accent-hover lg:inline-flex xl:px-4">
                {t('sendRequest')}
              </Link>
            </div>
          </div>
          {menuOpen ? <SiteMenu id="site-menu" menu={menu} settings={settings} onNavigate={() => setMenuOpen(false)} /> : null}
          {searchOpen ? <div id="site-search" className="glass-overlay absolute inset-x-0 top-full mt-2 rounded-card p-3 lg:left-auto lg:w-[min(100%,560px)]"><HeaderSearch autoFocus /></div> : null}
        </div>
        <CartDrawer />
      </header>
      <nav aria-label={t('mobileNav')} className="fixed inset-x-0 bottom-0 z-[85] border-t border-border bg-base/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-md lg:hidden">
        <div className="grid h-16 grid-cols-5">
          {mobileLinks.map(({ href, label, icon: Icon }) => {
            const active = isActivePath(pathname, href);
            return (
              <Link key={href} href={href} aria-current={active ? 'page' : undefined} className={cn('relative flex min-w-0 flex-col items-center justify-center gap-1 px-1 text-[11px] leading-none font-medium', active ? 'text-accent' : 'text-text-secondary hover:text-text')}>
                <span className="relative"><Icon aria-hidden size={20} />{href === '/rfq/' && visibleCount > 0 ? <span className="absolute -right-2 -top-1.5 min-w-4 rounded-full bg-accent px-1 text-center text-[10px] leading-4 text-text-on-accent">{visibleCount > 99 ? '99+' : visibleCount}</span> : null}</span>
                <span>{label}</span>
              </Link>
            );
          })}
          <button ref={mobileBtnRef} type="button" aria-expanded={mobileOpen} aria-haspopup="dialog" onClick={() => setMobileOpen(true)} className={cn('flex flex-col items-center justify-center gap-1 text-[11px] font-medium', mobileOpen ? 'text-accent' : 'text-text-secondary hover:text-text')}>
            <Menu aria-hidden size={20} />{t('more')}
          </button>
        </div>
      </nav>
      <MobileMenu open={mobileOpen} onOpenChange={setMobileOpen} menu={menu} settings={settings} onCloseAutoFocus={(event) => { event.preventDefault(); mobileBtnRef.current?.focus(); }} />
    </>
  );
}
