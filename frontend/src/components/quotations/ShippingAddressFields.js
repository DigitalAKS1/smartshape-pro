import React from 'react';
import { Truck, Copy } from 'lucide-react';

const inp = 'w-full h-10 px-3 rounded-md text-sm bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]';
const lbl = 'block text-xs text-[var(--text-muted)] mb-1';

export const SHIPPING_KEYS = ['shipping_name', 'shipping_address', 'shipping_city', 'shipping_state', 'shipping_pincode', 'shipping_phone'];
/** Unset means "same as billing" — every quotation made before this field existed. */
export const shipsToBilling = (q) => q?.shipping_same_as_billing !== false;

/**
 * Ship-to address of a quotation. The quote's existing address/city/state/pincode
 * IS the billing address; goods go there too unless the box is unticked.
 * `value` = the quotation/form object, `onChange(patch)` merges a patch into it.
 */
export default function ShippingAddressFields({ value, onChange }) {
  const same = shipsToBilling(value);
  const set = (k) => (e) => onChange({ [k]: e.target.value });
  const copyBilling = () => onChange({
    shipping_name: value.school_name || '', shipping_address: value.address || '', shipping_city: value.city || '',
    shipping_state: value.state || '', shipping_pincode: value.pincode || '', shipping_phone: value.customer_phone || '',
  });

  return (
    <div className="rounded-lg border border-[var(--border-color)] p-3 space-y-3" data-testid="shipping-address">
      <div className="flex flex-wrap items-center gap-2">
        <Truck className="h-4 w-4 text-[#e94560]" />
        <span className="text-sm font-semibold text-[var(--text-primary)]">Shipping Address</span>
        <label className="ml-auto inline-flex items-center gap-2 text-sm text-[var(--text-secondary)] cursor-pointer">
          <input type="checkbox" className="accent-[#e94560] h-4 w-4" checked={same} data-testid="shipping-same"
            onChange={e => onChange({ shipping_same_as_billing: e.target.checked })} />
          Same as billing address
        </label>
      </div>

      {same ? (
        <p className="text-xs text-[var(--text-muted)]">Goods will be sent to the billing address above. Untick if delivery is to another place (a branch, a transport godown, another city).</p>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="sm:col-span-2 flex justify-end -mb-1">
            <button type="button" onClick={copyBilling} className="inline-flex items-center gap-1 text-xs text-[#e94560] hover:underline">
              <Copy className="h-3 w-3" /> Copy from billing, then change
            </button>
          </div>
          <div>
            <label className={lbl}>Deliver to (name)</label>
            <input className={inp} value={value.shipping_name || ''} onChange={set('shipping_name')} placeholder="School / branch / person" />
          </div>
          <div>
            <label className={lbl}>Phone at delivery</label>
            <input className={inp} type="tel" value={value.shipping_phone || ''} onChange={set('shipping_phone')} placeholder="Mobile of the receiver" />
          </div>
          <div className="sm:col-span-2">
            <label className={lbl}>Street address *</label>
            <input className={inp} value={value.shipping_address || ''} onChange={set('shipping_address')} placeholder="Street / locality / landmark" data-testid="shipping-street" />
          </div>
          <div>
            <label className={lbl}>City</label>
            <input className={inp} value={value.shipping_city || ''} onChange={set('shipping_city')} placeholder="City" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={lbl}>State</label>
              <input className={inp} value={value.shipping_state || ''} onChange={set('shipping_state')} placeholder="State" />
            </div>
            <div>
              <label className={lbl}>PIN Code</label>
              <input className={inp} value={value.shipping_pincode || ''} onChange={set('shipping_pincode')} placeholder="PIN" maxLength={6} />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
