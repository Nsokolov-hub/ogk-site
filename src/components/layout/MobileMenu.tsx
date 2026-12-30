'use client';

import * as RD from '@radix-ui/react-dialog';
import { ArrowRight, ChevronDown, Mail, Phone, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { SiteSettings } from '@/types/settings';
import type { MenuSection } from '@/lib/site-menu';
import { Button } from '@/components/ui/Button';
import { Link } from '@/i18n/navigation';
import { track } from '@/lib/analytics';
import { LangSwitcher } from './LangSwitcher';

export function MobileMenu({ open, onOpenChange, menu, settings, onCloseAutoFocus }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  menu: MenuSection[];
  settings: SiteSettings;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const t = useTranslations('header');
  const tm = useTranslations('siteMenu');
  const close = () => onOpenChange(false);
  const catalog = menu.find((section) => section.key === 'catalog');
  const links = [
    { href: '/brands/', label: t('brands') }, { href: '/services/', label: t('services') },
    { href: '/solutions/', label: t('solutions') }, { href: '/about/', label: t('about') },
    { href: '/delivery/', label: tm('delivery') }, { href: '/documents/', label: tm('documents') },
    { href: '/substances/', label: tm('substances') }, { href: '/cas/', label: tm('cas') },
    { href: '/articles/', label: t('articles') }, { href: '/contacts/', label: t('contacts') },
  ];
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="fixed inset-0 z-[150] bg-base-deep/80 lg:hidden" />
        <RD.Content aria-describedby={undefined} onCloseAutoFocus={onCloseAutoFocus} className="fixed inset-0 z-[151] overflow-y-auto overscroll-contain bg-base px-4 pb-[max(24px,env(safe-area-inset-bottom))] data-[state=open]:animate-sheet-up lg:hidden">
          <div className="sticky -mx-4 top-0 z-10 flex min-h-16 items-center justify-between border-b border-border bg-base px-4">
            <RD.Title className="font-semibold text-text">{t('menuTitle')}</RD.Title>
            <RD.Close aria-label={t('closeMenu')} className="grid size-11 place-items-center rounded-full text-text hover:bg-surface"><X aria-hidden size={22} /></RD.Close>
          </div>
          <div className="mt-4 grid grid-cols-2 gap-2">
            <Button href={settings.phone.href} iconStart={<Phone aria-hidden size={16} />} onClick={() => track('click_phone', { place: 'mobile_menu' })}>{t('call')}</Button>
            <Button href={`mailto:${settings.emails.order}`} variant="secondary" iconStart={<Mail aria-hidden size={16} />} onClick={() => track('click_email', { place: 'mobile_menu' })}>{t('write')}</Button>
          </div>
          <nav aria-label={t('mainNav')} className="space-y-6 py-6">
            <div>
              <h2 className="mb-2 text-small font-medium text-text-secondary">{t('company')}</h2>
              <ul className="grid grid-cols-2 gap-2">
                {links.map((item) => <li key={item.href}><Link onClick={close} href={item.href} className="flex min-h-12 items-center rounded-card border border-border bg-surface px-3 py-2 text-small text-text hover:border-accent">{item.label}</Link></li>)}
              </ul>
            </div>
            {catalog ? <div>
              <h2 className="mb-2 text-small font-medium text-text-secondary">{catalog.label}</h2>
              <ul className="grid gap-2">
                {catalog.items.filter((item) => item.href.startsWith('/catalog/')).map((item) => <li key={item.href}><Link onClick={close} href={item.href} className="flex min-h-12 items-center justify-between gap-2 rounded-card border border-border px-3 py-3 text-small text-text hover:border-accent">{item.label}<ArrowRight aria-hidden size={16} className="shrink-0 text-accent" /></Link></li>)}
              </ul>
            </div> : null}
            {menu.filter((section) => section.key !== 'catalog' && section.items.length > 0).map((section) => <details key={section.key} className="group rounded-card border border-border bg-surface">
              <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-3 px-4 text-small font-semibold [&::-webkit-details-marker]:hidden">{section.label}<ChevronDown aria-hidden size={17} className="shrink-0 text-text-secondary group-open:rotate-180" /></summary>
              <ul className="space-y-1 px-4 pb-3">{section.items.map((item) => <li key={item.href}><Link onClick={close} href={item.href} className="block rounded-sm px-1 py-2 text-small text-text-secondary hover:text-accent">{item.label}</Link></li>)}</ul>
            </details>)}
          </nav>
          <div className="flex items-center justify-between gap-3 border-t border-border pt-5">
            <LangSwitcher />
            <Button href="/rfq/" onClick={close}>{t('sendRequest')}</Button>
          </div>
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}
