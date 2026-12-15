#!/usr/bin/env python3
import argparse, base64, hashlib, secrets, getpass

def main():
    p=argparse.ArgumentParser(description='Generate PBKDF2-SHA256 password hash for Family Ledger')
    p.add_argument('--iterations',type=int,default=600000)
    a=p.parse_args()
    if a.iterations < 100000: p.error('iterations must be >= 100000')
    one=getpass.getpass('Ledger password: '); two=getpass.getpass('Confirm password: ')
    if not one or one != two: p.error('passwords empty or do not match')
    salt=secrets.token_bytes(16); digest=hashlib.pbkdf2_hmac('sha256',one.encode(),salt,a.iterations)
    enc=lambda b:base64.urlsafe_b64encode(b).decode()
    print(f'pbkdf2_sha256${a.iterations}${enc(salt)}${enc(digest)}')
if __name__=='__main__': main()
