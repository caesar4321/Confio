import { gql } from '@apollo/client';

export type CalendarKind = 'payment' | 'ticket' | 'trip' | 'deadline' | 'none';

// Its own document: an older server rejects only this.
export const ANALYZE_ASSISTANT_CALENDAR = gql`
  mutation AnalyzeAssistantCalendar($titles: [String!]!, $consentVersion: Int!) {
    analyzeAssistantCalendar(titles: $titles, consentVersion: $consentVersion) {
      success
      error
      errorCode
      kinds
    }
  }
`;

// Copy is written here, never by the model.
export const KIND_LABELS: Record<CalendarKind, string | null> = {
  payment: 'Parece un pago',
  ticket: 'Parece un pasaje o una entrada',
  trip: 'Parece un viaje',
  deadline: 'Parece un vencimiento',
  none: null,
};

// Only whether she connected her phone calendar (no calendar or event), kept by the server so a reinstall or a new
// phone offers it back (Privacy §8). Own documents: an older server rejects only these, and nothing is offered.
export const GET_PHONE_CALENDAR = gql`
  query GetAssistantPhoneCalendar {
    assistantPhoneCalendar { connectedBefore googleCalendarViaGmail }
  }
`;

export const REMEMBER_PHONE_CALENDAR = gql`
  mutation RememberAssistantPhoneCalendar($connected: Boolean!) {
    rememberAssistantPhoneCalendar(connected: $connected) { success }
  }
`;
