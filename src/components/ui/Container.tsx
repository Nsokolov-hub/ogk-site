import type { ElementType, ReactNode } from 'react';
import { cn } from '@/lib/cn';

/** Общая ширина витрины и навигации. */
export function Container({
  as: Tag = 'div',
  className,
  children,
}: {
  as?: ElementType;
  className?: string;
  children: ReactNode;
}) {
  return <Tag className={cn('mx-auto w-full max-w-[1184px] px-4', className)}>{children}</Tag>;
}
