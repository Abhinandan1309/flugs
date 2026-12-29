"""Flugs: a desktop agent driven by a model you host yourself."""
import platform


def _not_this_way(*_):
    raise OSError("not asked")  # Python then finds out in another way


# When Windows takes more than a second to answer this, Python 3.12 can end with an access violation. It is asked at the first look for an access key.
platform._wmi_query = _not_this_way
