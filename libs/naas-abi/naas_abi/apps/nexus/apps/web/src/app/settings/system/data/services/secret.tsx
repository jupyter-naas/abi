'use client';

import { KeyRound, LockKeyhole } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { dm, navLabel, noun, Say } from '../data-text';
import type { ServiceView } from './types';

const NAME = /^[A-Za-z_][A-Za-z0-9_.-]*$/;

function HiddenValue() {
  const t = useTranslations('settings.platform.system.data.services.secret');
  return (
    <span className="data-masked-dots" aria-label={t('hiddenValue')}>
      ••••••••••••
    </span>
  );
}

export const secretView: ServiceView = {
  name: 'secret',
  label: navLabel('secrets'),
  description: dm('services.secret.description'),
  icon: LockKeyhole,
  noun: noun('secret'),
  entryIcon: () => KeyRound,
  level: () => ({
    columns: [
      {
        id: 'value',
        label: dm('columns.value'),
        width: 'minmax(120px, 0.5fr)',
        render: () => <HiddenValue />,
      },
    ],
    emptyTitle: dm('services.secret.emptyTitle'),
    emptyText: dm('services.secret.emptyText'),
  }),
  facts: () => [{ label: dm('services.secret.storedIn'), value: <Say text={dm('services.secret.everyAdapter')} /> }],
  createLabel: dm('services.secret.create'),
  editor: {
    language: () => 'plaintext',
    compact: true,
    secret: true,
    namePlaceholder: 'OPENAI_API_KEY',
    validateName: (name) =>
      NAME.test(name) ? null : dm('services.secret.invalidName'),
  },
  deleteWarning: () => dm('services.secret.deleteWarning'),
  revealSeconds: 30,
};
