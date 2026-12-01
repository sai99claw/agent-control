"""The parts of ticket_controller.py (#42), split by responsibility; ticket_controller.Controller
mixes them in and ticket_controller re-exports their module-level names.

    common      Stop, shared constants and helpers
    idle        what each undone ticket or group waits for (idle page lines)
    groups      step 2: open groups, main merged into waiting branches, set_group
    regression  step 2: regression and fix-round jobs, flaky lines
    landing     step 2: landing a verified group, the manual check, release record, fix tickets
    release     the release job after landing and what its result leads to
    dispatch    steps 3 and 4: issuers for ready tickets, one memory_keeper at a time
"""
