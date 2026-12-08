/** @type {import('next').NextConfig} */
const nextConfig = {
  typescript: {
    // Avoid spawning separate heavy tsc worker processes that crash low-RAM environments
    ignoreBuildErrors: true,
  },
  eslint: {
    ignoreDuringBuilds: true,
  },
  experimental: {
    serverComponentsExternalPackages: ['plotly.js', 'react-plotly.js'],
  },
  webpack: (config, { isServer, dev }) => {
    if (dev) {
      config.cache = {
        type: 'memory',
      };
    }
    if (isServer) {
      config.resolve.alias = {
        ...config.resolve.alias,
        'plotly.js': false,
        'react-plotly.js': false,
      };
    }
    return config;
  },
};

export default nextConfig;
