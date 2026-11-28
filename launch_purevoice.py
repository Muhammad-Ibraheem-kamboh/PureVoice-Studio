import webbrowser
import os
import sys

def main():
    url = "https://colab.research.google.com/drive/1yL2rqp_mhJydpJULNhui8iPgN2GhMl6D"
    # Open default browser
    webbrowser.open(url)
    print(f"Opening PureVoice Studio UI in your browser: {url}")
    # Keep console open until user closes
    input("Press Enter to exit...")

if __name__ == "__main__":
    main()
