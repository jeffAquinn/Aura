using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using Aura.Core;

namespace Aura.Client;

/// <summary>Windows Hello has no key for this, can't make one, or the person said no.</summary>
public sealed class HelloException(string message, int code = 0) : Exception(message)
{
    /// <summary>Windows' own code for what went wrong, for the person to look up.</summary>
    public int Code { get; } = code;
}

/// <summary>The owner's key, in Windows Hello's own key store ("Microsoft Passport Key Storage
/// Provider"), through Windows' calls and no package. The private half never leaves that store:
/// on a PC with a TPM it is in the TPM. The key is made so that Windows Hello asks for the
/// person's PIN, face or fingerprint each time it signs, and nothing here can sign without that.
/// With Windows Hello not set up there is no such store to use, and no other is tried.</summary>
[SupportedOSPlatform("windows")]
public sealed class HelloKey(string name = "OwnerKey") : IOwnerKey
{
    private const string Provider = "Microsoft Passport Key Storage Provider";
    private const int NoKey = unchecked((int)0x80090016);        // NTE_BAD_KEYSET
    private const int NoSuchKey = unchecked((int)0x8009000D);    // NTE_NO_KEY
    private const int NotFound = unchecked((int)0x80090011);     // NTE_NOT_FOUND
    private const int Cancelled = unchecked((int)0x80090036);    // NTE_USER_CANCELLED
    private const int CancelledToo = unchecked((int)0x800704C7); // ERROR_CANCELLED as an HRESULT
    private const int SignOnly = 2;                              // NCRYPT_ALLOW_SIGNING_FLAG
    private const int AskEveryTime = 1;                          // NCRYPT_NGC_CACHE_TYPE_PROPERTY_AUTH_MANDATORY_FLAG
    private const int Pkcs1 = 2;                                 // BCRYPT_PAD_PKCS1

    /// <summary>The key's name in the store: this Windows account's, under Aura's own name.</summary>
    private string Named => $"{WindowsIdentity.GetCurrent().User?.Value ?? throw new HelloException("Windows didn't say whose account this is.")}//Aura//{name}";

    public byte[]? Modulus()
    {
        using var store = Store.Open();
        var found = NCryptOpenKey(store.Handle, out var key, Named, 0, 0);
        if (found is NoKey or NoSuchKey or NotFound)
        {
            return null;
        }
        Check(found, "Windows Hello couldn't open the owner key.");
        try
        {
            Check(NCryptExportKey(key, IntPtr.Zero, "RSAPUBLICBLOB", IntPtr.Zero, null, 0, out var size, 0), "Windows Hello couldn't show the owner key's public half.");
            var blob = new byte[size];
            Check(NCryptExportKey(key, IntPtr.Zero, "RSAPUBLICBLOB", IntPtr.Zero, blob, size, out size, 0), "Windows Hello couldn't show the owner key's public half.");
            // BCRYPT_RSAKEY_BLOB: magic, bits, then the lengths of the exponent, the modulus and two primes; the exponent and the modulus follow.
            var (exponentBytes, modulusBytes) = (BitConverter.ToInt32(blob, 8), BitConverter.ToInt32(blob, 12));
            if (BitConverter.ToInt32(blob, 0) != 0x31415352 || 24 + exponentBytes + modulusBytes > size)
            {
                throw new HelloException("Windows Hello gave back something that isn't an RSA public key.");
            }
            var exponent = 0;
            foreach (var part in blob.AsSpan(24, exponentBytes))
            {
                exponent = checked(exponent * 256 + part);
            }
            return exponent == OwnerLines.Exponent
                ? blob.AsSpan(24 + exponentBytes, modulusBytes).ToArray()
                : throw new HelloException("The owner key has a public exponent Aura doesn't take.");
        }
        finally
        {
            _ = NCryptFreeObject(key);
        }
    }

    public void Create(IntPtr window)
    {
        using var store = Store.Open();
        Check(NCryptCreatePersistedKey(store.Handle, out var key, "RSA", Named, 0, 0), "Windows Hello couldn't make a key. Is Windows Hello set up (a PIN, at least)?");
        try
        {
            Set(key, "Length", 2048);
            Set(key, "Key Usage", SignOnly);
            Set(key, "NgcCacheType", AskEveryTime);
            Shown(key, "Make Aura's owner key on this PC", window);
            Check(NCryptFinalizeKey(key, 0), "Windows Hello didn't make the key.");
        }
        finally
        {
            _ = NCryptFreeObject(key);
        }
    }

    public byte[] Sign(byte[] message, string what, IntPtr window)
    {
        using var store = Store.Open();
        var found = NCryptOpenKey(store.Handle, out var key, Named, 0, 0);
        if (found is NoKey or NoSuchKey or NotFound)
        {
            throw new HelloException("This PC has no owner key.", found);
        }
        Check(found, "Windows Hello couldn't open the owner key.");
        try
        {
            Set(key, "PinCacheIsGestureRequired", 1);  // a person's gesture now: an earlier one doesn't count
            Shown(key, what, window);
            var hash = SHA256.HashData(message);
            var algorithm = Marshal.StringToHGlobalUni("SHA256");
            try
            {
                var padding = new Padding { Algorithm = algorithm };
                var signature = new byte[512];  // room for a key of 4,096 bits; asked once, so Windows Hello asks once
                Check(NCryptSignHash(key, ref padding, hash, hash.Length, signature, signature.Length, out var size, Pkcs1), "Windows Hello didn't sign.");
                return signature.AsSpan(0, size).ToArray();
            }
            finally
            {
                Marshal.FreeHGlobal(algorithm);
            }
        }
        finally
        {
            _ = NCryptFreeObject(key);
        }
    }

    /// <summary>Remove the key from Windows Hello's store. The enrolled public half in the distro
    /// then has nothing that can answer for it.</summary>
    public bool Delete()
    {
        using var store = Store.Open();
        var found = NCryptOpenKey(store.Handle, out var key, Named, 0, 0);
        if (found is NoKey or NoSuchKey or NotFound)
        {
            return false;
        }
        Check(found, "Windows Hello couldn't open the owner key.");
        Check(NCryptDeleteKey(key, 0), "Windows Hello couldn't remove the owner key.");  // frees the handle too
        return true;
    }

    /// <summary>What Windows Hello's own window says it is asked for, and the window it belongs to.</summary>
    private static void Shown(IntPtr key, string what, IntPtr window)
    {
        if (window != IntPtr.Zero)
        {
            var handle = BitConverter.GetBytes(window.ToInt64());
            Check(NCryptSetProperty(key, "HWND Handle", handle, IntPtr.Size, 0), "Windows Hello couldn't be shown over the app's window.");
        }
        var text = Encoding.Unicode.GetBytes(what + "\0");
        Check(NCryptSetProperty(key, "Use Context", text, text.Length, 0), "Windows Hello couldn't be told what it is asked for.");
    }

    private static void Set(IntPtr key, string property, int value) =>
        Check(NCryptSetProperty(key, property, BitConverter.GetBytes(value), sizeof(int), 0), $"Windows Hello didn't take the key's setting '{property}'.");

    private static void Check(int code, string otherwise)
    {
        if (code == 0)
        {
            return;
        }
        throw code is Cancelled or CancelledToo
            ? new HelloException("Windows Hello was closed without a yes, so nothing was signed.", code)
            : new HelloException($"{otherwise} ({new Win32Exception(code).Message.TrimEnd('.')}; 0x{code:X8})", code);
    }

    private sealed class Store : IDisposable
    {
        public IntPtr Handle { get; private init; }

        public static Store Open()
        {
            var code = NCryptOpenStorageProvider(out var handle, Provider, 0);
            return code == 0
                ? new Store { Handle = handle }
                : throw new HelloException($"Windows Hello's key store can't be used on this PC, and Aura uses no other for the owner key. (0x{code:X8})", code);
        }

        public void Dispose() => _ = NCryptFreeObject(Handle);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Padding
    {
        public IntPtr Algorithm;
    }

    [DllImport("ncrypt.dll", CharSet = CharSet.Unicode)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptOpenStorageProvider(out IntPtr provider, string name, int flags);

    [DllImport("ncrypt.dll", CharSet = CharSet.Unicode)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptOpenKey(IntPtr provider, out IntPtr key, string name, int keySpec, int flags);

    [DllImport("ncrypt.dll", CharSet = CharSet.Unicode)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptCreatePersistedKey(IntPtr provider, out IntPtr key, string algorithm, string name, int keySpec, int flags);

    [DllImport("ncrypt.dll", CharSet = CharSet.Unicode)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptSetProperty(IntPtr handle, string property, byte[] value, int size, int flags);

    [DllImport("ncrypt.dll")]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptFinalizeKey(IntPtr key, int flags);

    [DllImport("ncrypt.dll", CharSet = CharSet.Unicode)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptExportKey(IntPtr key, IntPtr exportKey, string blobType, IntPtr parameters, byte[]? output, int size, out int result, int flags);

    [DllImport("ncrypt.dll")]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptSignHash(IntPtr key, ref Padding padding, byte[] hash, int hashSize, byte[] signature, int size, out int result, int flags);

    [DllImport("ncrypt.dll")]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptDeleteKey(IntPtr key, int flags);

    [DllImport("ncrypt.dll")]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern int NCryptFreeObject(IntPtr handle);
}
