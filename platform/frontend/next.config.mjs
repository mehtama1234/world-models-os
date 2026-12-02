const upstream=process.env.WORLDOS_BACKEND_URL || 'http://127.0.0.1:8099';
export default {
  devIndicators:false,
  async rewrites(){return [{source:'/api/v1/:path*',destination:upstream+'/api/v1/:path*'}]},
};
