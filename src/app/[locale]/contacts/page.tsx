import type { Metadata } from 'next';
import { Clock, Mail, MapPin, Phone } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { Requisites } from '@/components/content/Requisites';
import { TrackedLink } from '@/components/layout/TrackedLink';
import { breadcrumbsLd, JsonLd, organizationLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { getSiteSettings } from '@/lib/api';
import type { ContactsPageContent } from '@/types/content';
import { previewParam } from '@/lib/content';
import { getTrustPage } from '@/lib/content-api';
import { ensurePage } from '@/lib/page-guard';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }>; searchParams: Promise<{ preview?: string }> };

export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale } = await params;
  const page = ensurePage(await getTrustPage<ContactsPageContent>('contacts', locale, previewParam((await searchParams).preview)), locale);
  return pageMetadata({ locale, path: '/contacts/', title: page.title, description: page.description, hasEn: page.hasEn });
}

/**
 * Контакты (ТЗ 2.1, SEO-14): телефон, e-mail, адрес и часы работы — те же, что в подвале,
 * в разметке Organization и в карточке Яндекс Бизнеса.
 */
export default async function ContactsPage({ params, searchParams }: Props) {
  const { locale } = await params;
  const page = ensurePage(await getTrustPage<ContactsPageContent>('contacts', locale, previewParam((await searchParams).preview)), locale);
  setRequestLocale(locale);
  const t = await getTranslations('trust');
  const tc = await getTranslations('catalog');
  const settings = await getSiteSettings(locale);
  const breadcrumbs: BreadcrumbItem[] = [{ label: tc('home'), href: '/' }, { label: page.h1 }];
  const mapHref = `https://yandex.ru/maps/?text=${encodeURIComponent(settings.address.mapQuery)}`;
  const big = 'text-h4 font-semibold text-text transition-colors hover:text-accent';
  const card = 'min-w-0 rounded-card border border-border bg-surface p-5';
  const label = 'flex items-center gap-2 text-small font-medium text-text-secondary';

  return (
    <>
      <JsonLd data={[breadcrumbsLd(breadcrumbs, SITE_URL, locale, '/contacts/'), organizationLd(settings)]} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={page.h1} lead={page.lead} size="h1" />

        <div className="mt-8 grid min-w-0 gap-5 lg:grid-cols-2 lg:items-start lg:gap-6">
          <div className="grid min-w-0 gap-3">
          <section className={card}>
            <h2 className={label}>
              <Phone aria-hidden size={20} strokeWidth={1.5} className="text-accent" />
              {t('contacts.phone')}
            </h2>
            <TrackedLink href={settings.phone.href} event="click_phone" params={{ place: 'contacts' }} className={`${big} mt-2 inline-flex min-h-11 items-center`}>
              {settings.phone.display}
            </TrackedLink>
          </section>
          <section className={card}>
            <h2 className={label}>
              <Mail aria-hidden size={20} strokeWidth={1.5} className="text-accent" />
              {t('contacts.email')}
            </h2>
            <div className="mt-3 flex flex-col gap-3">
              <p>
                <TrackedLink href={`mailto:${settings.emails.order}`} event="click_email" params={{ place: 'contacts' }} className="chem-wrap font-semibold text-text transition-colors hover:text-accent">
                  {settings.emails.order}
                </TrackedLink>
                <span className="mt-1 block text-small text-text-secondary">{t('contacts.orderEmail')}</span>
              </p>
              <p>
                <TrackedLink href={`mailto:${settings.emails.info}`} event="click_email" params={{ place: 'contacts' }} className="chem-wrap font-semibold text-text transition-colors hover:text-accent">
                  {settings.emails.info}
                </TrackedLink>
                <span className="mt-1 block text-small text-text-secondary">{t('contacts.infoEmail')}</span>
              </p>
            </div>
          </section>
          <section className={card}>
            <h2 className={label}>
              <MapPin aria-hidden size={20} strokeWidth={1.5} className="text-accent" />
              {t('contacts.address')}
            </h2>
            <address className="mt-3 text-body font-medium not-italic text-text">{settings.address.full}</address>
            <a href={mapHref} target="_blank" rel="noopener noreferrer" className="mt-2 inline-flex min-h-11 w-fit items-center text-body font-medium text-accent underline-offset-2 hover:underline">
              {t('contacts.map')}
              <span className="sr-only"> {t('newTab')}</span>
            </a>
          </section>
          <section className={card}>
            <h2 className={label}>
              <Clock aria-hidden size={20} strokeWidth={1.5} className="text-accent" />
              {t('contacts.hours')}
            </h2>
            <p className="mt-3 text-body font-semibold text-text">{settings.hours}</p>
            <p className="mt-2 text-small text-text-secondary">{t('contacts.hoursNote')}</p>
          </section>
          </div>
          <RequestBlock title={t('contacts.formTitle')} text={t('contacts.formText')} docs={settings.docs} formType="contacts_request" layout="stack" />
        </div>

        <div className="mt-12">
          <section aria-labelledby="contacts-requisites" className="grid gap-4 lg:grid-cols-[minmax(0,4fr)_minmax(0,7fr)] lg:gap-8">
            <h2 id="contacts-requisites" className="text-h3 font-medium text-text">
              {t('requisites.title')}
            </h2>
            <Requisites settings={settings} />
          </section>
        </div>
      </Container>
    </>
  );
}
