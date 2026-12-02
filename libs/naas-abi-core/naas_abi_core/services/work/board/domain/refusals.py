"""Why a task's branch can't change right now, as every TargetRules adapter says it (the board reads them too)."""

BUILD_CUTTING = "Its build is cutting the checkout right now: the branch it lands on can't change any more."
LANDING = "It is landing right now: the branch it lands on can change once that's done."
DISCARDING = (
    "Its work is being discarded right now: there will be nothing left to land."
)
