import type { Metadata } from 'next';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import { HeroSearch } from '@/components/home/HeroSearch';
import { HomeDirections, RequestSteps } from '@/components/home/HomeDirections';
import { HomeContentLinks } from '@/components/home/HomeContentLinks';
import { BrandsSection } from '@/components/home/BrandsSection';
import { ServicesSection } from '@/components/home/ServicesSection';
import { SpecialOffers } from '@/components/home/SpecialOffers';
import { NotFoundBanner } from '@/components/home/NotFoundBanner';
import { ProductsSection } from '@/components/home/ProductsSection';
import { RequestSection } from '@/components/home/RequestSection';
import { SubscribeSection } from '@/components/home/SubscribeSection';
import { JsonLd, organizationLd, websiteLd } from '@/components/seo/JsonLd';
import { getCatalogTree, getHomeContent, getSiteSettings } from '@/lib/api';
import { previewParam } from '@/lib/content';
import { previewMetadata } from '@/lib/page-guard';
import { pageMetadata } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }>; searchParams: Promise<{ preview?: string }> };

export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: 'home.meta' });
  const preview = previewParam((await searchParams).preview);
  return previewMetadata(pageMetadata({ locale, path: '/', title: t('title'), description: t('description'), hasEn: true }), !!preview);
}

export default async function HomePage({ params, searchParams }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const preview = previewParam((await searchParams).preview);
  const [content, settings, tree] = await Promise.all([getHomeContent(locale, preview), getSiteSettings(locale), getCatalogTree(locale)]);

  return (
    <div className="store-home">
      <JsonLd data={[organizationLd(settings), websiteLd(settings, locale)]} />
      <HeroSearch search={content.hero.search} intro={content.hero.slides[0]} categories={tree} />
      <HomeDirections categories={tree} slides={content.hero.slides.slice(1)} />
      <ProductsSection content={content.products} locale={locale} />
      <SpecialOffers />
      <BrandsSection brands={content.brands} promo={content.promo} />
      <ServicesSection services={content.services} />
      <RequestSteps />
      <HomeContentLinks locale={locale} />
      <NotFoundBanner />
      <RequestSection request={content.request} docs={settings.docs} />
      <SubscribeSection subscribe={content.subscribe} docs={settings.docs} />
    </div>
  );
}
