declare module 'jsbarcode' {
  const JsBarcode: (element: Element | string | null, data: string, options?: Record<string, unknown>) => void;
  export default JsBarcode;
}
