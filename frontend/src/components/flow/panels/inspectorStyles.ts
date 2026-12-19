// components/flow/panels/inspectorStyles.ts
// Shared looks for the Flow editor's node inspector and its field groups.

/** A field's label: the app's micro label, as the Label primitive asks dense forms to pass. */
export const FIELD_LABEL =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/**
 * An Input or Textarea-height control in a field: 36 on a tablet, the dense-form 28 from 1280.
 * The 12 text keeps the value inside the 28 box, as the small Select draws it.
 */
export const FIELD_INPUT = 'h-9 xl:h-7 xl:text-xs'

/**
 * A SelectTrigger in a field, the same heights as FIELD_INPUT. The trigger sets its height on
 * `data-[size=default]`, which outranks a bare height class, so the override names it too.
 */
export const FIELD_SELECT = 'data-[size=default]:h-9 xl:data-[size=default]:h-7 xl:text-xs'

/** A square icon button that sits beside or inside a field control, at the control's height. */
export const FIELD_ICON = 'size-9 xl:size-7'

/** A text button in a field (a choice, Add Leg), at the height of the controls beside it. */
export const FIELD_BUTTON = 'h-9 xl:h-7'

/** A choice button at rest; the selected look comes from the choice. */
export const CHOICE_OFF = 'border-edge text-text-2 hover:bg-raised'

/** A neutral choice that is selected: the kind of a thing, not a side. */
export const CHOICE_ON = 'border-foreground bg-pressed text-foreground'

/** The buy side selected: the solid side fill of the Button `buy` variant. */
export const CHOICE_BUY = 'border-buy bg-buy text-on-fill'

/** The sell side selected: the solid side fill of the Button `sell` variant. */
export const CHOICE_SELL = 'border-sell bg-sell text-on-fill'

/** A side word drawn as a tag, as the order nodes draw it. */
export const TAG_BUY = 'rounded-sm bg-buy-soft px-1.5 text-buy'
export const TAG_SELL = 'rounded-sm bg-sell-soft px-1.5 text-sell'
