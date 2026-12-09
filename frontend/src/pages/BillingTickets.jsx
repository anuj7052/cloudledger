import { BillingPage } from '../components/billing-ui/workspace';
import TicketReport from '../components/Common/TicketReport';
import { useCanAdminister } from '../hooks/useCanAdminister';

/* Freshdesk tickets of all billing customers linked to Freshsales, with period filters. */
export default function BillingTickets() {
  const admin = useCanAdminister();
  return <BillingPage title="Support tickets" description="Freshdesk tickets of your billing customers: how many came in and how many were resolved, by month, rolling period, financial year or custom dates.">
    <TicketReport canEdit={!!admin} />
  </BillingPage>;
}
