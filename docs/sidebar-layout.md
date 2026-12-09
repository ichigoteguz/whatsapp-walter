# WhatsApp Web sidebar reference

Clean CLX windowless sample: 1365 x 900 viewport; sidebar rectangle
(x=65, y=154, width=409, height=746). All 18 sampled points landed inside
the chat list. No outside layer or modal intercepted a point.

These dimensions are observations, not hard-coded click coordinates.
Walter samples the current sidebar proportionally and verifies the exact
target row before a click. It can dismiss a new overlay without matching
its exact wording if WhatsApp has a verified live sidebar, no open chat,
one dialog with no protected signals or input fields, and exactly one
native, non-navigation Close control. It only uses Close. Other overlays
remain visible and can produce sidebar_page_overlay; they are not removed.
A real Windows helper disconnect returned to the QR login and reported
relink_required while the separate windowless browser stayed linked.

The probe returns geometry and counters only. It never saves a screenshot,
chat labels, avatars, message previews, or page HTML.
