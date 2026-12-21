'use client';

import { PrivateGate } from '@/components/view-as/private-to-person';
import UsagePage from './usage';

export default function Page() {
  return <PrivateGate what="Usage"><UsagePage /></PrivateGate>;
}
