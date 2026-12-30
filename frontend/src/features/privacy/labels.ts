import type { Schemas } from "@/services/api";

type Kind = Schemas["PrivacyRequestIn"]["kind"];

export const KINDS: Record<Kind, [name: string, todo: string]> = {
  access: ["Wants to know what is kept", "Find the person and give them a copy."],
  copy: ["Wants their data to take along", "Find the person and give them the file."],
  correction: ["Wants something corrected", "Correct the record of the customer or supplier."],
  erasure: ["Wants to be deleted", "Erase the people on the page of the customer. Papers that the law requires stay."],
  objection: ["Does not want this use", "Stop the use, for example calls, or explain why it has to go on."],
};
export const BASES: Record<Schemas["ActivityIn"]["basis"], string> = {
  consent: "They agreed",
  contract: "Needed for a contract with them",
  legal_obligation: "Required by law",
  vital_interests: "To protect a life",
  public_interest: "In the public interest",
  legitimate_interests: "Our legitimate interest, weighed against theirs",
};
export const LANGUAGES: Record<Schemas["NoticeIn"]["language"], string> = { en: "English", sw: "Kiswahili" };
export const WHERE: Record<Schemas["Found"]["where"], string> = {
  customer: "Customer",
  customer_contact: "Person at a customer",
  supplier_contact: "Person at a supplier",
  delivery: "Signed for a delivery",
  invoice_details: "Details for invoices",
  request: "Earlier request",
};
