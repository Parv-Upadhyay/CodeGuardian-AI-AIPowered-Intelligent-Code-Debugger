"""Demo 2 - Runtime Bug: Unhandled NoneType Dereference."""


class UserProfile:
    def __init__(self, bio: str = ""):
        self.bio = bio


class User:
    def __init__(self, profile: UserProfile = None):
        self.profile = profile


def get_bio(user: User) -> str:
    """Extract bio from user object.
    Bug: If user is None or user.profile is None, raises AttributeError at runtime.
    """
    return user.profile.bio


if __name__ == "__main__":
    try:
        print(get_bio(None))
    except AttributeError as e:
        print(f"Runtime Crash Caught: {e}")
