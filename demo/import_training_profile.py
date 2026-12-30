if __package__:
    from modules.common.legacy_entry import forward
else:
    from _entry import forward

forward(__name__, "modules.profiling.src.import_training_profile")
