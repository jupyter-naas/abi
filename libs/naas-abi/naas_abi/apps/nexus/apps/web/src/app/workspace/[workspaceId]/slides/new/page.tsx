'use client';

import { msg, type Text } from '@/i18n/message';
import { useEffect, useRef } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { OfficeCreateLoader } from '@/components/office/office-create-loader';
import { officeCreateTemplateId } from '@/components/office/office-create';
import {
  beginOfficeCreate,
  failOfficeCreate,
  setOfficeCreatePhase,
  useOfficeCreateStore,
} from '@/components/office/office-create-state';

export default function NewSlidesProjectPage() {
  const params = useParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const started = useRef(false);
  const t = useTranslations('slides.editor.starter');
  const phase = useOfficeCreateStore((s) => s.phase);
  const error = useOfficeCreateStore((s) => s.error);

  useEffect(() => {
    if (!workspaceId || started.current) return;
    started.current = true;
    if (!useOfficeCreateStore.getState().kind) beginOfficeCreate('deck');
    const templateId = officeCreateTemplateId(
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search),
    );
    void (async () => {
      const fallback = msg('documents.office.create.failed', { kind: 'deck' });
      let errorMessage = (detail: unknown): Text => (detail ? String(detail) : fallback);
      try {
        // A failed chunk load (deploy, network) must surface too, not spin.
        const lib = await import('@/lib/create-slides-project');
        const { slidesApiErrorMessage, startNewPresentation, starterSlides } = lib;
        errorMessage = (detail) => slidesApiErrorMessage(detail, '') || fallback;
        await startNewPresentation(
          workspaceId,
          (href) => {
            setOfficeCreatePhase('opening');
            router.replace(href);
          },
          templateId,
          // The organization's theme, then a starter sequence the person changes (#2207).
          starterSlides({
            agenda: t('agenda'),
            section: t('section'),
            content: t('content'),
            text: t('text'),
            closing: t('closing'),
          }),
        );
      } catch (e) {
        failOfficeCreate(errorMessage((e as Error).message));
      }
    })();
  }, [workspaceId, router, t]);

  return <OfficeCreateLoader kind="deck" phase={phase} error={error} />;
}
