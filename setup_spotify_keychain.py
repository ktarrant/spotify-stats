# setup_spotify_keychain.py
import getpass
import keyring

SERVICE = "spotify-api"
CLIENT_ID_KEY = "client_id"
CLIENT_SECRET_KEY = "client_secret"

def main():
    print("This will store your Spotify API credentials in your system keychain.")
    client_id = getpass.getpass("Enter your Spotify Client ID: ")
    client_secret = getpass.getpass("Enter your Spotify Client Secret: ")

    keyring.set_password(SERVICE, CLIENT_ID_KEY, client_id.strip())
    keyring.set_password(SERVICE, CLIENT_SECRET_KEY, client_secret.strip())
    print("✅ Stored in keychain under service 'spotify-api'.")

if __name__ == "__main__":
    main()
