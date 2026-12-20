"""Entry point for the dummy buggy app. Run this to trigger the crash."""

from auth import login_user


def main():
    profile = login_user("alice")
    print("Loaded profile:", profile)


if __name__ == "__main__":
    main()
