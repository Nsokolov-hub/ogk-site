import type { ReactNode } from 'react';
import type { BreadcrumbItem } from '@/types/content';
import { Breadcrumbs } from '@/components/layout/Breadcrumbs';
import { cn } from '@/lib/cn';

/**
 * Начало внутренней страницы: хлебные крошки (ТЗ 11.4), один H1 и вводный абзац.
 * size="title" — рабочие страницы (товар, бренд), size="h1" — страницы-посадочные (услуги, о компании).
 */
export function PageHeader({
  breadcrumbs,
  title,
  lead,
  size = 'title',
  aside,
  children,
  className,
}: {
  breadcrumbs: BreadcrumbItem[];
  title: ReactNode;
  lead?: ReactNode;
  size?: 'title' | 'h1';
  aside?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn('pt-24 lg:pt-28', className)}>
      <Breadcrumbs items={breadcrumbs} />
      <div className={cn('mt-4 grid gap-5 lg:gap-8', aside && 'lg:grid-cols-[minmax(0,1fr)_auto] lg:items-end lg:gap-10')}>
        <div className="min-w-0">
          <h1 className={cn('chem-wrap font-semibold text-text', size === 'h1' ? 'max-w-[27ch] text-h1' : 'max-w-[42ch] text-title')}>{title}</h1>
          {lead ? <p className="mt-3 max-w-[64ch] text-lead text-text-secondary md:mt-4">{lead}</p> : null}
          {children}
        </div>
        {aside}
      </div>
    </header>
  );
}
