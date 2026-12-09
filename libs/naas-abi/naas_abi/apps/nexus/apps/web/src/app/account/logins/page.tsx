'use client';

import { PrivateGate } from '@/components/view-as/private-to-person';
import LoginsPage from './logins';

export default function Page() {
  // The person's logins stay private in a view: nothing is asked for.
  return (
    <PrivateGate what="logins">
      <LoginsPage />
    </PrivateGate>
  );
}
