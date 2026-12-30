import { FileText, Mail, MapPin, Phone } from 'lucide-react';
import { getTranslations } from 'next-intl/server';
import type { SiteSettings } from '@/types/settings';
import { Container } from '@/components/ui/Container';
import { Logo } from '@/components/ui/Logo';
import { Link } from '@/i18n/navigation';
import { LangSwitcher } from './LangSwitcher';
import { FOOTER_NAV } from './navigation';
import { TrackedLink } from './TrackedLink';

export async function Footer({ settings }: { settings: SiteSettings }) {
  const t = await getTranslations('footer');
  const th = await getTranslations('header');
  const tm = await getTranslations('siteMenu');
  const year = new Date().getFullYear();
  const linkClass = 'transition-colors hover:text-accent';
  const extra = [{ href: '/substances/', label: tm('substances') }, { href: '/delivery/', label: tm('delivery') }, { href: '/documents/', label: tm('documents') }];
  return (
    <footer className="mt-16 border-t border-border bg-base-deep py-8 md:mt-24 md:py-12">
      <Container>
        <div className="flex items-center justify-between gap-5 border-b border-border pb-6">
          <Link href="/" aria-label={th('home')} className="inline-block rounded-sm"><Logo alt="" className="h-10" /></Link>
          <LangSwitcher />
        </div>
        <div className="grid gap-8 py-8 md:grid-cols-[minmax(0,1.15fr)_minmax(0,1.2fr)_minmax(0,1fr)]">
          <div className="space-y-3 text-small text-text-secondary">
            <h2 className="font-semibold text-text">{th('contacts')}</h2>
            <TrackedLink href={settings.phone.href} event="click_phone" params={{ place: 'footer' }} className={`flex items-center gap-2 font-semibold text-text ${linkClass}`}><Phone aria-hidden size={16} className="shrink-0 text-accent" />{settings.phone.display}</TrackedLink>
            <TrackedLink href={`mailto:${settings.emails.order}`} event="click_email" params={{ place: 'footer' }} className={`flex items-center gap-2 break-all ${linkClass}`}><Mail aria-hidden size={16} className="shrink-0 text-accent" />{settings.emails.order}</TrackedLink>
            <TrackedLink href={`mailto:${settings.emails.info}`} event="click_email" params={{ place: 'footer' }} className={`flex items-center gap-2 break-all ${linkClass}`}><Mail aria-hidden size={16} className="shrink-0 text-accent" />{settings.emails.info}</TrackedLink>
            <p className="flex gap-2"><MapPin aria-hidden size={16} className="mt-0.5 shrink-0 text-accent" />{settings.address.full}</p>
            <p>{settings.hours}</p>
          </div>
          <nav aria-label={t('nav')}>
            <h2 className="mb-3 text-small font-semibold text-text">{t('nav')}</h2>
            <ul className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-small text-text-secondary">
              {FOOTER_NAV.map((item) => <li key={item.key}><Link href={item.href} className={linkClass}>{t(`menu.${item.key}`)}</Link></li>)}
              {extra.map((item) => <li key={item.href}><Link href={item.href} className={linkClass}>{item.label}</Link></li>)}
            </ul>
          </nav>
          <div className="flex flex-col gap-3 text-small text-text-secondary">
            <h2 className="font-semibold text-text">{t('documents')}</h2>
            <a href={settings.docs.consent} target="_blank" rel="noopener" className={linkClass}>{t('consent')}<span className="sr-only"> {t('newTab')}</span></a>
            <a href={settings.docs.privacy} target="_blank" rel="noopener" className={linkClass}>{t('privacy')}<span className="sr-only"> {t('newTab')}</span></a>
            <a href={settings.docs.card} target="_blank" rel="noopener" className={`inline-flex items-center gap-2 ${linkClass}`}><FileText aria-hidden size={17} className="shrink-0 text-accent" />{t('card')}<span className="sr-only"> {t('newTab')}</span></a>
          </div>
        </div>
        <p className="border-t border-border pt-5 text-caption leading-relaxed text-text-secondary">{t('copyright', { year, name: settings.legal.name, inn: settings.legal.inn, kpp: settings.legal.kpp, ogrn: settings.legal.ogrn })}</p>
      </Container>
    </footer>
  );
}
