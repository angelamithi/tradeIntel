import { api, call } from "@/services/api";

const blob = { parseAs: "blob" } as const;

export const papers = {
  quotation: (id: string) => () =>
    call(api.GET("/api/v1/quotations/{quotation_id}/pdf", { params: { path: { quotation_id: id } }, ...blob })),
  proForma: (id: string) => () =>
    call(api.GET("/api/v1/sales-orders/{order_id}/pro-forma", { params: { path: { order_id: id } }, ...blob })),
  invoice: (id: string) => () =>
    call(api.GET("/api/v1/invoices/{invoice_id}/pdf", { params: { path: { invoice_id: id } }, ...blob })),
  creditNote: (id: string) => () =>
    call(api.GET("/api/v1/credit-notes/{note_id}/pdf", { params: { path: { note_id: id } }, ...blob })),
  receipt: (id: string) => () =>
    call(api.GET("/api/v1/customer-payments/{payment_id}/pdf", { params: { path: { payment_id: id } }, ...blob })),
  delivery: (id: string) => () =>
    call(api.GET("/api/v1/deliveries/{delivery_id}/pdf", { params: { path: { delivery_id: id } }, ...blob })),
  statement: (id: string, from_day: string, to_day: string) => () =>
    call(
      api.GET("/api/v1/customers/{customer_id}/statement/pdf", {
        params: { path: { customer_id: id }, query: { from_day, to_day } },
        ...blob,
      }),
    ),
  purchaseOrder: (id: string) => () =>
    call(api.GET("/api/v1/purchase-orders/{order_id}/pdf", { params: { path: { order_id: id } }, ...blob })),
};
