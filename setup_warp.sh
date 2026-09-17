#!/bin/bash

echo "Adding Cloudflare repository..."
curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg | sudo gpg --yes --dearmor --output /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ noble main" | sudo tee /etc/apt/sources.list.d/cloudflare-client.list

echo "Updating apt and installing cloudflare-warp..."
sudo apt-get update
sudo apt-get install -y cloudflare-warp

echo "Configuring WARP in proxy mode..."
# Try both old and new CLI syntaxes
warp-cli registration new || warp-cli register
warp-cli set-mode proxy || warp-cli mode proxy
warp-cli set-proxy-port 4000 || warp-cli proxy port 4000
warp-cli connect

echo "WARP proxy is now active on socks5://127.0.0.1:4000"
echo "You can test it with: curl -x socks5://127.0.0.1:4000 https://www.cloudflare.com/cdn-cgi/trace/"
