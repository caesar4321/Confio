// The site has said 2027 since the end of 2026; from 2028 on it follows the calendar.
export const copyrightYear = () => Math.max(2027, new Date().getFullYear());
