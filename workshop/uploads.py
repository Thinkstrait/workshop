from contextlib import contextmanager


@contextmanager
def files_go_too():
    """For everything that saves uploaded files and rows of the database together: gives a list for the
    files. If something goes wrong, the database undoes its part, and this deletes the files."""
    files = []
    try:
        yield files
    except BaseException:
        for file in files:
            file.delete(save=False)
        raise
