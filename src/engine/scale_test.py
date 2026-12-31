"""The v1.1.17 open-loop benchmark is archived in Git, not valid for alpha.1."""
def run_multi_seed_evaluation(*args, **kwargs):
    raise RuntimeError(
        "Legacy matched-input benchmark retired: it reported policy scores as "
        "resource savings. Closed-loop validation is planned for alpha.2."
    )


if __name__ == "__main__":
    run_multi_seed_evaluation()
