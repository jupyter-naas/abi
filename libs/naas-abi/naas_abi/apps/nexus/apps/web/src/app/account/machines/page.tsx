'use client';

import { PrivateGate } from '@/components/view-as/private-to-person';
import MachinesPage from './machines';

export default function Page() {
  // The person's machines stay private in a view: nothing is asked for.
  return (
    <PrivateGate what="machines">
      <MachinesPage />
    </PrivateGate>
  );
}
